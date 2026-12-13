"""Generate private picker thumbnails, one local WebGL model at a time."""
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bandori_chess.server import BandoriChessApp, create_http_server


def main():
    dest = ROOT / "private" / "portraits"
    dest.mkdir(exist_ok=True, parents=True)
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=dest)))
        app = BandoriChessApp(ROOT, runtime=tmp, config_path=tmp / "settings.json")
        stack.callback(app.close)
        server = stack.enter_context(create_http_server(app, port=0))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        browser = stack.enter_context(sync_playwright()).chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 400, "height": 510}, device_scale_factor=2)
        page.route("**/portraits", lambda route: route.fulfill(content_type="text/html", body="""
            <link rel="stylesheet" href="/styles.css">
            <body style="margin:0;background:#29253d">
              <div id="webStage" style="width:400px;height:510px">
                <canvas id="webActor"></canvas><span hidden id="webActorStatus"></span>
              </div>
              <button hidden id="importWebModel"></button><input hidden id="webFolder">
            </body>"""))
        page.goto(f"http://127.0.0.1:{server.server_port}/portraits", wait_until="networkidle")
        page.evaluate("""async outfits => {
            const { createActor } = await import('/web_actor.js');
            window.actor = createActor(console.warn, outfits);
        }""", app.web_models.outfits)
        for player, outfits in app.web_models.outfits.items():
            model = outfits[0]["id"]
            page.evaluate("""async ([player, model]) => {
                await actor.select(player, model);
                if (document.querySelector('#webStage').dataset.model !== model)
                    throw Error('Failed to load ' + player);
                for (let i=0; i<4; i++) await new Promise(requestAnimationFrame);
            }""", [player, model])
            page.screenshot(path=dest / f"{player}.png", scale="css",
                            clip={"x": 96, "y": 52, "width": 208, "height": 208})
            print(player, flush=True)


if __name__ == "__main__":
    main()
