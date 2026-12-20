"""Real chess + WebGL. Pass --cloud to exercise configured dialogue and voice services."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import sys
import threading
import tempfile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bandori_chess.server import BandoriChessApp, create_http_server


def run(cloud):
    shots = ROOT / ".runtime/ui_shots"
    shots.mkdir(exist_ok=True, parents=True)
    settings = ROOT / "private/config.json"
    before = settings.read_bytes() if settings.is_file() else None
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=shots.parent)))
        app = BandoriChessApp(ROOT, runtime=tmp, config_path=settings if cloud else tmp / "config.json")
        stack.callback(app.close)
        assert app.engine.has_stockfish and "soyo" in app.web_models.outfits, "Requires private voice/model assets and Stockfish"
        if not cloud:
            def recording(*args, timing, **kwargs):
                timing['source'] = 'offline'
                return (ROOT / "private/audio_reference/soyo.mp3").read_bytes()

            app.tts_cloner.synthesize = recording
        app.tts_cloner.prewarm_voice = lambda *a, **kw: True
        app.session.new_game(character="soyo", commentary_mode="quiet" if cloud else "every_turn", generate_greeting=False,
                             start_fen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 2")
        server = stack.enter_context(create_http_server(app, port=0))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        browser = stack.enter_context(sync_playwright()).chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width":1440, "height":900})
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)[:140]))
        page.on("request", lambda r: errors.append("native request") if any(
            k in r.url for k in ["/api/stage/", "/api/cast/", "/api/pet/toggle"]) else None)
        page.on("console", lambda m: print("console:", m.text[:140]) if m.type == "error" else None)
        page.set_default_timeout(9000)
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        page.wait_for_load_state("networkidle")
        page.wait_for_selector('#webStage[data-state="ready"]')
        assert page.locator("#webActor").evaluate("e => !!e.getContext('webgl2') && e.height>0")
        page.evaluate("""cloud => {
          const {App, extractFocusSquares, linePerformance} = window.__bandoriChess;
          Object.assign(App.voice, {enabled:true, available:true, language:cloud?'Japanese':'Chinese'});
          if (!cloud) {
            const sqs = extractFocusSquares({text: '先看 O-O 稳住王翼，再注意 exd5 与 Nbd2 的衔接！'});
            if (sqs.join(',') !== 'g1,d5,d2') throw new Error('unexpected focus squares: ' + sqs.join(','));
            const perf = linePerformance({text: '从 a8 盯到 h1！', lead_action: 'thinking', action: 'serious'});
            if (perf.leadLook === perf.look || perf.leadLook[2] === perf.look[2]) {
              throw new Error('dual-square gaze failed to split leadLook and look');
            }
          }
          window.cues=[];
          const stage=document.getElementById('webStage');
          new MutationObserver(()=>window.cues.push(stage.dataset.action))
            .observe(stage,{attributes:true,attributeFilter:['data-action']});
        }""", cloud)
        page.click('.sq[data-sq="e2"]')
        page.click('.sq[data-sq="e4"]')
        page.wait_for_selector('#webStage[data-action="thinking"]')
        if app.web_models.outfits.get("soyo"):
            page.wait_for_selector('#webStage[data-motion="mtn_thinking01_C"]')
            assert page.get_attribute("#webStage", "data-model") == "adv_live2d_soyo_004_casual_spring_01"
        page.wait_for_timeout(260)
        page.screenshot(path=shots / "chess_web_thinking.png")
        page.wait_for_function("window.__bandoriChess.App.state.moves.length===2 && !window.__bandoriChess.App.busy")
        print("moves:", page.evaluate("window.__bandoriChess.App.state.moves.map(m=>m.uci)"),
              "actions:", page.evaluate("window.cues"), flush=True)
        if not cloud:
            page.wait_for_function('''() => {
                const t = window.__bandoriChess.App.voiceTimings.at(-1);
                return t.playing != null && t.subtitle != null;
            }''')
            trace = page.evaluate('window.__bandoriChess.App.voiceTimings.at(-1)')
            print('move timing (ms):', trace, flush=True)
            assert trace['kind'] == 'move' and trace['source'] == 'offline'
            assert trace['commentaryStart'] <= trace['landed'] <= trace['subtitle']
            assert trace['commentaryStart'] <= trace['commentaryEnd'] <= trace['request']
            assert trace['request'] <= trace['response'] <= trace['decodeStart'] <= trace['decodeEnd'] <= trace['playing']
            assert trace['landed'] <= trace['playing']
        page.fill("#chatInput", "你觉得这个开局怎么样？请简短回答。")
        with page.expect_response("**/api/game/chat", timeout=35000) as response:
            page.click("#btnSendChat")
        msg = response.value.json()["message"]
        print("LLM:", msg["used_llm"], "action:", msg["action"], flush=True)
        if cloud:
            assert msg["used_llm"]
        page.wait_for_selector('#webStage[data-speaking="true"]', timeout=30000)
        page.wait_for_function("Number(document.getElementById('webStage').dataset.mouth)>25")
        if not cloud:
            assert msg["lead_action"] == "thinking"
            page.wait_for_selector('#webStage[data-gaze="board"][data-motion="mtn_thinking01_C"]')
            page.screenshot(path=shots / "dialogue_lead.png")
            page.wait_for_selector('#webStage[data-speaking="true"][data-gaze="center"][data-motion^="mtn_smile"]')
            assert page.get_attribute("#webStage", "data-expression").startswith("exp_smile")
            smile = page.get_attribute("#webStage", "data-motion")
            face = page.get_attribute("#webStage", "data-expression")
            print("voice transition at", page.evaluate("window.__bandoriChess.App.currentAudio.currentTime"), flush=True)
        page.screenshot(path=shots / "chess_web_speaking.png")
        print("motion:", page.get_attribute("#webStage","data-motion"),
              "expression:", page.get_attribute("#webStage","data-expression"))
        print("speaking:", page.inner_text("#webActorStatus"), flush=True)
        page.evaluate("window.__bandoriChess.App.currentAudio.pause()")
        page.wait_for_selector('#webStage[data-mouth="0"][data-action="idle"]')
        page.evaluate("window.__bandoriChess.App.currentAudio.play()")
        page.wait_for_selector('#webStage[data-speaking="true"]')
        if not cloud:
            page.wait_for_selector(f'#webStage[data-motion="{smile}"][data-expression="{face}"]')
            page.evaluate("window.__bandoriChess.App.currentAudio.currentTime=.3")
            page.wait_for_selector('#webStage[data-speaking="true"][data-gaze="board"][data-action="thinking"]')
        page.evaluate("window.__bandoriChess.App.currentAudio.currentTime=window.__bandoriChess.App.currentAudio.duration-.2")
        page.wait_for_function("!window.__bandoriChess.App.currentAudio")
        page.wait_for_selector('#webStage[data-mouth="0"][data-action="idle"]')
        if not cloud:
            page.evaluate('''() => {
              const {App, galPresentLine} = window.__bandoriChess;
              galPresentLine({text:'先看看刚才这一步，中心的兵往前走了。接下来，你想让哪一匹马先出来呢？',
                              action:'smile'}, App.state.character);
            }''')
            talking = '#webStage[data-speaking="true"][data-action="smile"]'
            page.wait_for_selector(talking + '[data-gaze="center"][data-motion^="mtn_smile"]')
            motion = page.get_attribute('#webStage', 'data-motion')
            assert motion != smile
            audio = 'window.__bandoriChess.App.currentAudio'
            page.wait_for_selector(talking + '[data-gaze="board"]')
            glance = page.evaluate(audio + '.currentTime')
            page.wait_for_selector(talking + '[data-gaze="center"]')
            assert page.get_attribute('#webStage', 'data-motion') == motion
            page.evaluate(f'{audio}.currentTime={glance + .1}')
            page.wait_for_selector(talking + f'[data-gaze="board"][data-motion="{motion}"]')
            page.evaluate(f'{audio}.currentTime={audio}.duration-.65')
            page.wait_for_selector(talking + '[data-gaze="center"]')
            page.wait_for_function('!' + audio)
            print('single gesture glance and seek (s):', glance, flush=True)
        page.evaluate("window.__bandoriChess.App.voice.enabled=false")
        if not cloud:
            page.evaluate("""() => {
              const {App, galPresentLine} = window.__bandoriChess;
              galPresentLine(App.state.chat_history.at(-1), App.state.character);
            }""")
            page.wait_for_selector('#webStage[data-speaking="false"][data-action="thinking"]')
            page.wait_for_selector('#webStage[data-speaking="false"][data-action="smile"][data-mouth="0"][data-motion^="mtn_smile"]')
            assert page.get_attribute("#webStage", "data-motion") != motion
            page.click('#btnReplaySubtitle')
            page.wait_for_selector('#webStage[data-speaking="true"][data-action="thinking"]')
            assert page.evaluate('window.__bandoriChess.App.voiceTimings.at(-1).kind') == 'replay'
            page.evaluate(f'{audio}.currentTime={audio}.duration-.2')
            page.wait_for_function('!' + audio)
            # Sicilian, 1.e4 c5 2.Nf3 d6 3.Bb5+. No dialogue is needed for this reaction.
            app.session.new_game(character="soyo", commentary_mode="quiet", generate_greeting=False,
                                 start_fen="rnbqkbnr/pp2pppp/3p4/2p5/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3")
            page.reload(wait_until="networkidle")
            page.wait_for_selector('#webStage[data-state="ready"]')
            page.evaluate("window.__bandoriChess.App.voice.enabled=false")
            page.click('.sq[data-sq="f1"]')
            page.click('.sq[data-sq="b5"]')
            page.wait_for_function("window.__bandoriChess.App.state.moves.length===2 && !window.__bandoriChess.App.busy")
            mood = app.session.serialize_state()["table_mood"]
            assert mood["notice"] and mood["strength"] > 0 and not app.session.chat_history
            selector = f'#webStage[data-action="idle"][data-mouth="0"][data-expression^="exp_{mood["rest"]}"]'
            page.wait_for_selector(selector)
            assert page.inner_text("#relMood") == mood["label"]
            page.reload(wait_until="networkidle")
            page.wait_for_selector(selector)
            page.evaluate("Object.assign(window.__bandoriChess.App.voice,{enabled:false,available:true,language:'Chinese'})")
            page.click("#btnTakeback")
            page.wait_for_selector('#webStage[data-mood=""][data-action="idle"]:not([data-expression])')
            assert not app.session.move_records
            print("quiet check, resting face, reload and rewind:", mood, flush=True)
        page.click("#btnOpenNewGameModal")
        page.wait_for_selector("#setupCostume")
        assert page.locator(".char-card").count() == len(app.catalog.list_all())
        page.locator(".char-card img").evaluate_all("""async images => {
          for (const image of images) image.loading = 'eager';
          await Promise.all(images.map(image => image.decode()));
        }""")
        page.screenshot(path=shots / "wardrobe.png")
        costume = page.select_option("#setupCostume", index=1)[0]
        page.click("#btnConfirmStartGame")
        page.wait_for_selector(f'#webStage[data-state="ready"][data-model="{costume}"]')
        assert app.session.costume == costume
        page.wait_for_function("window.__bandoriChess.App.state.chat_history.length > 0", timeout=35000)
        if not cloud:
            # Hold a real request open while the player switches opponents.
            release, finished = threading.Event(), threading.Event()
            stack.callback(release.set)
            synthesize = app.tts_cloner.synthesize

            def delayed(*args, **kwargs):
                release.wait(15)
                finished.set()
                return synthesize(*args, **kwargs)

            app.tts_cloner.synthesize = delayed
            with page.expect_request("**/api/tts/speak"):
                page.click("#btnReplaySubtitle")
            page.wait_for_function("!!window.__bandoriChess.App.voiceRequest")
        page.click("#btnOpenNewGameModal")
        page.locator(".char-card").filter(has_text="千早爱音").click()
        page.check("#setupRandomCostume")
        assert page.is_disabled("#setupCostume")
        with page.expect_response("**/api/game/new") as new_game:
            page.click("#btnConfirmStartGame")
        state = new_game.value.json()["state"]
        assert state["random_costume"] and state["character"] == "anon"
        outfit = state["costume"]
        page.wait_for_selector(f'#webStage[data-state="ready"][data-model="{outfit}"]')
        page.wait_for_function("window.__bandoriChess.App.state.chat_history.length > 0", timeout=35000)
        if not cloud:
            release.set()
            assert finished.wait(3)
            page.wait_for_load_state("networkidle")
            assert page.evaluate("""() => {
                const {App} = window.__bandoriChess;
                return !App.currentAudio && !App.voiceRequest &&
                  App.state.chat_history.every(m => m.character === 'anon');
            }""")
            assert page.get_attribute("#webStage", "data-mouth") == "0"
            app.tts_cloner.synthesize = synthesize
            print("late voice discarded after switch: OK")
        page.reload(wait_until="networkidle")
        page.wait_for_selector(f'#webStage[data-state="ready"][data-model="{outfit}"]')
        page.evaluate("window.__bandoriChess.App.voice.enabled=false")
        page.click("#btnOpenNewGameModal")
        assert page.is_checked("#setupRandomCostume")
        # Switching back to Soyo in the picker restores her saved costume (costume) and unchecks random
        page.locator(".char-card").filter(has_text="长崎素世").click()
        assert not page.is_checked("#setupRandomCostume")
        assert page.input_value("#setupCostume") == costume
        assert "拿手开局" in page.inner_text("#selectedPersonaDetail")
        page.locator(".char-card").filter(has_text="千早爱音").click()
        assert page.is_checked("#setupRandomCostume")
        print("manual, switch player, per-char wardrobe memory, random, reload:", costume, outfit)
        page.set_input_files("#webFolder", ROOT / "web_stage/public/lin")
        assert page.input_value("#setupCostume") == "local:lin"
        page.click("#btnConfirmStartGame")
        page.wait_for_function("document.querySelector('#webActorStatus').textContent.startsWith('lin')")
        page.wait_for_function("window.__bandoriChess.App.state.chat_history.some(m => m.role==='assistant')",timeout=35000)
        assert page.get_attribute("#webStage","data-speaking") == "false"
        assert page.get_attribute("#webStage","data-action") != "idle"
        assert not errors, errors
        page.set_viewport_size({"width":390,"height":844})
        page.locator("#webStage").scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        page.screenshot(path=shots / "chess_web_mobile.png")
        print("pause, resume, end, model import, muted greeting: OK")
    assert (settings.read_bytes() if settings.is_file() else None) == before


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud", action="store_true")
    run(parser.parse_args().cloud)
