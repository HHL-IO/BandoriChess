"""Run against an isolated settings file and database; no cloud calls."""
import json
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

from bandori_chess.server import BandoriChessApp, create_http_server
from bandori_chess.table_mood import TableMood, turn_mood


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class BandoriChessTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        runtime = PROJECT_ROOT / ".runtime"
        runtime.mkdir(exist_ok=True)
        tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=runtime)))
        cls.app = BandoriChessApp(PROJECT_ROOT, runtime=tmp, config_path=tmp / "config.json")
        cls.player = cls.app.catalog.default
        cls.httpd = create_http_server(cls.app, host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.close()

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(self.base_url + path, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def _get_bytes(self, path: str) -> bytes:
        with urllib.request.urlopen(self.base_url + path, timeout=20) as r:
            return r.read()

    def _post(self, path: str, payload: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload or {}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_01_web_catalog(self):
        data = self._get("/api/characters")
        chars = {p["character"]: p for p in data["characters"]}
        self.assertEqual(set(chars), {c for b in data["bands"] for c in b["characters"]})
        self.assertFalse(any(m.startswith(("bandori_core", "bandori_models", "bandori_llm", "PySide6")) for m in sys.modules))
        self.assertNotIn("pet_status", self._get("/api/state")["state"])
        for path in ("/api/pet/status", "/api/pixel/rana.webp", "/private/config.json", "/api/cast/frame/soyo"):
            with self.assertRaises(urllib.error.HTTPError) as exc:
                self._get_bytes(path)
            self.assertEqual(exc.exception.code, 404)
        for key, player in chars.items():
            for outfit in player["costumes"]:
                url = "/web-models/" + outfit["id"] + "/actor.model3.json"
                manifest = self._get(url)["FileReferences"]
                self.assertTrue(manifest["Moc"].endswith(".moc3"))
                self.assertTrue(manifest["Expressions"] and manifest["Motions"])

    def test_02_costume_is_authoritative(self):
        outfits = self.app.web_models.outfits.get("soyo", [])
        if len(outfits) < 2:
            self.skipTest("Requires the private wardrobe")
        def start(**kwargs):
            return self._post("/api/game/new", {"character":"soyo", **kwargs})["state"]
        first, second = [item["id"] for item in outfits[:2]]
        self.assertEqual(start(costume=second)["costume"], second)
        with self.assertRaises(urllib.error.HTTPError) as exc:
            start(costume="old-costume")
        self.assertEqual(exc.exception.code, 400)
        self.assertEqual(self._get("/api/state")["state"]["costume"], second)
        with patch("bandori_chess.game_session.random.choice", return_value=first):
            self.assertEqual(start(random_costume=True)["costume"], first)
        self.assertEqual(self._post("/api/game/move", {"from":"e2", "to":"e4"})["state"]["costume"], first)
        with patch("bandori_chess.game_session.random.choice", return_value=second):
            self.assertEqual(start(random_costume=True, costume=first)["costume"], second)

    def test_03_live_match_chat_hint_and_takeback(self) -> None:
        res = self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "commentary_mode": "every_turn",
        })
        self.assertEqual(res["state"]["character"], self.player)
        comm = self._post("/api/game/commentary")
        self.assertIsNotNone(comm["message"])
        self.assertTrue(comm["message"]["text"])

        # Play 1. e4; the opponent replies automatically.
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})
        st = moved["state"]
        self.assertEqual(len(st["moves"]), 2)
        self.assertEqual(st["moves"][0]["san"], "e4")
        self.assertIn(st["moves"][0]["classification"], ("book", "best", "excellent", "good"))

        turn_comm = self._post("/api/game/commentary")
        self.assertIsNotNone(turn_comm["message"])

        # Free chat with board awareness
        chat_res = self._post("/api/game/chat", {"text": "现在局势怎么样？给我一点提示吧～"})
        self.assertTrue(chat_res["message"]["text"])
        self.assertGreaterEqual(chat_res["relationship"]["familiarity"], 1)

        # Request engine + persona hint
        hint_res = self._post("/api/game/hint")
        self.assertEqual(len(hint_res["best_move_uci"]), 4)
        self.assertTrue(hint_res["message"]["text"])

        # Takeback restores board to 0 moves
        tb_res = self._post("/api/game/takeback")
        self.assertEqual(len(tb_res["state"]["moves"]), 0)

    def test_04_blunder_detection_and_full_game_review(self) -> None:
        # Import Fool's Mate PGN to verify Book + Blunder (??) + Accuracy % + Retry Mistake
        fools_pgn = "1. f3 e5 2. g4 Qh4#"
        imp = self._post("/api/game/import_pgn", {"pgn": fools_pgn})
        self.assertEqual(len(imp["state"]["moves"]), 4)
        self.assertTrue(imp["state"]["outcome"]["over"])
        self.assertEqual(imp["state"]["outcome"]["winner"], "black")

        rev_res = self._post("/api/game/review")
        rev = rev_res["review"]
        self.assertIn("accuracy", rev["white"])
        self.assertIn("accuracy", rev["black"])
        # White played 2. g4?? walking into mate in 1 -> must record a blunder & lower accuracy than Black!
        self.assertGreaterEqual(rev["white"]["counts"]["blunder"], 1)
        self.assertGreater(rev["black"]["accuracy"], rev["white"]["accuracy"])
        self.assertTrue(rev["coach_comment"]["text"])

        # Ask the opponent to explain ply 3 (2. g4??)
        self._post("/api/game/new", {"character": self.player, "user_color": "white"})
        self._post("/api/game/import_pgn", {"pgn": fools_pgn})
        coach = self._post("/api/game/coach_move", {"ply": 3})
        self.assertTrue(coach["message"]["text"])

        # Retry Mistake from ply 3 rewinds board right before 2. g4??
        retried = self._post("/api/game/retry_ply", {"ply": 3})
        self.assertEqual(len(retried["state"]["moves"]), 2)
        self.assertFalse(retried["state"]["outcome"]["over"])

    def test_05_review_is_deterministic(self) -> None:
        """The same move list must always be graded identically.

        Regression: analysis used a wall-clock Limit and reused a warm transposition
        table, so importing one PGN twice produced different accuracies and Elos.
        """
        pgn = (
            "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 "
            "8. c3 O-O 9. h3 Nb8 10. d4 Nbd7 11. Nbd2 Bb7 12. Bc2 Re8 13. Nf1 Bf8 "
            "14. Ng3 g6 15. a4 c5 16. d5 c4 17. Bg5 h6 18. Be3 Nc5 19. Qd2 h5 20. Bxc5 dxc5"
        )
        scores = []
        for _ in range(3):
            imp = self._post("/api/game/import_pgn", {"pgn": pgn})
            rev = imp["state"]["review"]
            scores.append((
                rev["white"]["accuracy"], rev["black"]["accuracy"],
                rev["white"]["acpl"], rev["black"]["acpl"],
            ))
        self.assertEqual(len(set(scores)), 1, f"Review must be reproducible, got {scores}")

    def test_06_import_pgn_isolates_chat(self) -> None:
        """Importing a PGN starts a new game, so the old conversation must not carry over."""
        self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "commentary_mode": "every_turn",
        })
        self._post("/api/game/move", {"from": "e2", "to": "e4"})
        self._post("/api/game/commentary")
        before = self._get("/api/state")["state"]["chat_history"]
        self.assertGreater(len(before), 0, "need at least one message to prove isolation")

        imported = self._post("/api/game/import_pgn", {"pgn": "1. f3 e5 2. g4 Qh4#"})
        self.assertEqual(imported["state"]["chat_history"], [])

    def test_07_retry_never_swaps_sides(self) -> None:
        """Retrying a move must never silently hand the user the other colour."""
        # User is White; ply 2 is the AI's reply. Retrying it must keep White as the user.
        self._post("/api/game/new", {"character": self.player, "user_color": "white"})
        self._post("/api/game/move", {"from": "e2", "to": "e4"})
        st = self._post("/api/game/retry_ply", {"ply": 2})["state"]
        self.assertEqual(st["user_color"], "white")
        self.assertEqual(st["ai_color"], "black")

        # Same guarantee when the user plays Black and rewinds to the very start.
        self._post("/api/game/new", {"character": self.player, "user_color": "black"})
        st = self._post("/api/game/retry_ply", {"ply": 1})["state"]
        self.assertEqual(st["user_color"], "black")
        self.assertEqual(st["ai_side"] if "ai_side" in st else st["ai_color"], "white")
        self.assertEqual(st["turn"], "black", "user must be the one to move after rewinding")

    def test_08_coach_prompt_pins_its_data_source(self) -> None:
        """The coach prompt must pin its numbers so the model cannot cite older games."""
        self._post("/api/game/new", {"character": self.player, "user_color": "white"})
        self._post("/api/game/import_pgn", {"pgn": "1. f3 e5 2. g4 Qh4#"})
        captured = {}
        bridge = self.app.session.bridge
        original = bridge.generate_chess_dialogue

        def spy(**kwargs):
            captured["prompt"] = kwargs.get("trigger_prompt", "")
            return original(**kwargs)

        bridge.generate_chess_dialogue = spy
        try:
            self._post("/api/game/review")
        finally:
            bridge.generate_chess_dialogue = original

        prompt = captured.get("prompt", "")
        self.assertIn("数据来源硬约束", prompt)
        self.assertIn("历史对话", prompt)  # tells the model old numbers are void
        self.assertIn("本局总手数", prompt)

    def test_09_isolated_relationship_and_dialogue(self):
        self._post("/api/llm/settings", {"llm_api_url":"http://127.0.0.1:1", "llm_model_id":"mock"})
        try:
            with patch.object(self.app.bridge, "_call_llm_sync", return_value=("好棋！<ja>いい手ね！</ja>[wink]", "stop")) as call:
                reply = self._post("/api/game/chat", {"text":"谢谢！"})["message"]
                self.assertEqual((reply["text"], reply["speech"], reply["action"]), ("好棋！", "いい手ね！", "wink"))
                self.assertIn("FEN", call.call_args.kwargs["messages"][0]["content"])
            self.assertGreater(self._get("/api/state")["state"]["relationship"]["trust"], 50)
        finally:
            self._post("/api/llm/settings", {"llm_api_url":""})

    def test_10_demo_without_assets(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            demo = BandoriChessApp(Path(tmp))
            try:
                self.assertEqual(demo.session.character, "lin")
                self.assertTrue(demo.session.flush_pending_commentary()["text"])
                self.assertEqual(len(demo.session.play_user_move("e2", "e4")["moves"]), 2)
            finally:
                demo.close()

    def test_11_two_gestures_survive_reload_without_speaking_the_tags(self):
        self._post("/api/game/new", {"character": self.player})
        self._post("/api/llm/settings", {"llm_api_url":"http://127.0.0.1:1", "llm_model_id":"mock"})
        try:
            line = "原来如此，好棋！<ja>なるほど、いい手ね！</ja>[thinking][smile]"
            with patch.object(self.app.bridge, "_call_llm_sync", return_value=(line, "stop")):
                msg = self._post("/api/game/chat", {"text":"怎么看？"})["message"]
            self.assertEqual((msg["lead_action"], msg["action"]), ("thinking", "smile"))
            self.assertEqual((msg["text"], msg["speech"]), ("原来如此，好棋！", "なるほど、いい手ね！"))
            self.assertEqual(self._get("/api/state")["state"]["chat_history"][-1], msg)
        finally:
            self._post("/api/llm/settings", {"llm_api_url":""})

    def test_12_reply_after_rematch_cannot_change_chat_or_relationship(self):
        session = self.app.session
        session.new_game(character=self.player)
        original = self.app.bridge.generate_chess_dialogue
        before = session.serialize_state()["relationship"]

        def delayed(**kwargs):
            session.new_game(character=self.player)
            return original(**kwargs)

        with patch.object(self.app.bridge, "generate_chess_dialogue", side_effect=delayed):
            with self.assertRaisesRegex(ValueError, "棋局已变化"):
                session.chat_with_girl("谢谢！")
        state = session.serialize_state()
        self.assertEqual(state["chat_history"], [])
        self.assertEqual(state["relationship"], before)

    def test_13_personality_and_event_decay(self):
        persona = self.app.catalog.get(self.player)
        bold = replace(persona, aggression=.9, risk_appetite=.8, positional_weight=.3)
        cautious = replace(persona, aggression=.3, risk_appetite=.2, positional_weight=.8)
        user = dict(classification="good", is_capture=False, gives_check=True)
        ai = dict(user, mover="black", gives_check=False, white_win_pct=50)
        first = turn_mood(bold, TableMood(), user, ai, None, None, 1)
        other = turn_mood(cautious, TableMood(), user, ai, None, None, 1)
        self.assertNotEqual((first.notice, first.reply), (other.notice, other.reply))
        repeated = turn_mood(bold, first, user, ai, user, ai, 2)
        self.assertNotEqual(repeated.notice, "surprised")
        quiet = dict(user, gives_check=False)
        softer = turn_mood(bold, first, quiet, ai, user, ai, 2)
        self.assertEqual(softer.label, first.label)
        self.assertLess(softer.strength, first.strength)
        self.assertFalse(softer.notice or softer.reply)
        self.assertFalse(turn_mood(bold, softer, quiet, ai, quiet, ai, 3).prompt())
        for mover, event in (("white", "ahead"), ("black", "pressure")):
            move = dict(ai, mover=mover, white_win_pct=80)
            beat = turn_mood(cautious, TableMood(), quiet, move, None, None, 1)
            self.assertEqual(beat.event, event)
            for n in range(2, 6):
                beat = turn_mood(cautious, beat, quiet, move, quiet, move, n)
            self.assertFalse(beat.label, "An unchanged evaluation must not retrigger the reaction")

    def test_14_silent_mood_rewinds_and_resets(self):
        session = self.app.session
        before = session.new_game(character=self.player, commentary_mode="quiet", generate_greeting=False)
        first = session.play_user_move("e2", "e4")
        end = session.resign()
        self.assertEqual(end["table_mood"]["label"], "欣喜")
        self.assertEqual(session.takeback()["table_mood"], before["table_mood"])
        self.assertEqual(first["relationship"], before["relationship"])
        self.assertFalse(first["has_pending_commentary"])
        session.new_game(character=self.player, commentary_mode="quiet", generate_greeting=False,
                         start_fen="rnbqkbnr/pp2pppp/3p4/2p5/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3")
        checked = session.play_user_move("f1", "b5")
        mood = checked["table_mood"]
        self.assertTrue(mood["strength"] and mood["notice"])
        self.assertEqual(session.serialize_state()["table_mood"], mood)
        self.assertIn(mood["label"], session.build_llm_board_context()["mood_prompt"])
        move = next(iter(session.board.legal_moves)).uci()
        session.play_user_move(move[:2], move[2:4])
        self.assertEqual(session.takeback()["table_mood"], mood)
        self.assertEqual(session.retry_from_ply(1)["table_mood"], before["table_mood"])
        self.assertEqual(session.import_pgn_or_fen("1. e4 e5")["table_mood"], before["table_mood"])
        self.assertEqual(session.new_game(character=self.player)["table_mood"], before["table_mood"])

    def test_15_repeated_errors_guide_both_offline_and_model_dialogue(self):
        session = self.app.session
        session.new_game(character=self.player, user_color="black", commentary_mode="smart")
        classify = self.app.engine.classify_move

        def controlled_grade(board, move, **kwargs):
            record = classify(board, move, **kwargs)
            record["classification"] = "good" if board.turn else "mistake"
            return record

        with patch.object(self.app.engine, "classify_move", side_effect=controlled_grade):
            session.play_user_move("e7", "e5")
            state = session.play_user_move("b8", "c6")
        self.assertEqual(state["table_mood"]["label"], "关切")
        message = session.flush_pending_commentary()
        self.assertIn("慢一点", message["text"])
        self.assertEqual(message["action"], "smile")
        self._post("/api/llm/settings", {"llm_api_url":"http://127.0.0.1:1", "llm_model_id":"mock"})
        try:
            with patch.object(self.app.bridge, "_call_llm_sync", return_value=(
                    "慢慢来。<ja>ゆっくりね。</ja>[thinking][nod]", "stop")) as call:
                msg = session.chat_with_girl("接下来该怎么走？")
            self.assertIn("接连失误", call.call_args.kwargs["messages"][0]["content"])
            self.assertEqual((msg["lead_action"], msg["action"]), ("thinking", "nod"))
            self.assertEqual(session.serialize_state()["table_mood"], state["table_mood"])
        finally:
            self._post("/api/llm/settings", {"llm_api_url":""})

    def test_16_local_voice_supersedes_stale_request_without_cloud_fallback(self):
        import io
        import subprocess
        import urllib.error
        import wave
        from bandori_chess import local_voice

        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\x00\x00" * 2400)
        sample_wav = buf.getvalue()
        worker_code = (
            "import json,queue,sys,threading,time\n"
            f"WAV={sample_wav!r}\n"
            "out=sys.stdout.buffer; jobs=queue.Queue(); cancel={'u':0}\n"
            "def rd():\n"
            "  for ln in sys.stdin.buffer:\n"
            "    m=json.loads(ln)\n"
            "    if m[0]=='cancel': cancel['u']=max(cancel['u'],int(m[1]))\n"
            "    else: jobs.put(m)\n"
            "  jobs.put(None)\n"
            "threading.Thread(target=rd,daemon=True).start()\n"
            "while (m:=jobs.get()) is not None:\n"
            "  _,job,txt,*_=m\n"
            "  if 'SLOW' in txt:\n"
            "    t=time.monotonic()\n"
            "    while job>cancel['u'] and time.monotonic()-t<10: time.sleep(0.02)\n"
            "  if job<=cancel['u']: out.write(b'0\\n')\n"
            "  else: out.write(f'{len(WAV)}\\n'.encode()+WAV)\n"
            "  out.flush()\n"
        )
        ref = Path(tempfile.NamedTemporaryFile(dir=PROJECT_ROOT / ".runtime", delete=False).name)
        self.addCleanup(ref.unlink, missing_ok=True)
        spawned = []

        def fake_ensure():
            lv = self.app.local_voice
            if lv.worker and lv.worker.poll() is None:
                return lv.worker
            lv._stop()
            lv.worker = subprocess.Popen(
                [sys.executable, "-I", "-B", "-u", "-c", worker_code],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            spawned.append(lv.worker)
            return lv.worker

        self._post("/api/voice/settings", {"provider": "local", "enabled": True, "language": "Chinese"})
        self.addCleanup(self._post, "/api/voice/settings", {"provider": "cloud"})
        with (
            patch.object(local_voice, "installed", return_value=True),
            patch.object(self.app.local_voice, "_ensure_worker", side_effect=fake_ensure),
            patch.object(self.app.tts_cloner, "_find_ref_audio", return_value=("r", ref, "参考")),
            patch.object(self.app.tts_cloner, "synthesize", side_effect=AssertionError("cloud fallback forbidden")),
        ):
            def speak_raw(text: str) -> tuple[int, bytes, str]:
                req = urllib.request.Request(
                    self.base_url + "/api/tts/speak",
                    data=json.dumps({"character": self.player, "text": text}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        return r.status, r.read(), r.headers.get("X-Audio-Source", "")
                except urllib.error.HTTPError as e:
                    return e.code, e.read(), ""

            first_res = []
            t1 = threading.Thread(target=lambda: first_res.append(speak_raw("SLOW 第一句旧台词")))
            t1.start()
            while not spawned:
                threading.Event().wait(0.02)
            threading.Event().wait(0.1)
            status2, body2, src2 = speak_raw("第二句新台词")
            t1.join(timeout=5)
            self.assertEqual(first_res[0][0], 204)
            self.assertEqual(first_res[0][1], b"")
            self.assertEqual((status2, src2, body2[:4]), (200, "local", b"RIFF"))

            # Starting a new game also cancels stale in-flight synthesis without killing the worker.
            second_res = []
            t2 = threading.Thread(target=lambda: second_res.append(speak_raw("SLOW 上一局尾句")))
            t2.start()
            threading.Event().wait(0.1)
            self._post("/api/game/new", {"character": self.player, "commentary_mode": "quiet"})
            t2.join(timeout=5)
            self.assertEqual(second_res[0][0], 204)
            self.assertIsNone(spawned[-1].poll())

            # Failure (>500 chars) returns 400 and never calls cloud TTS.
            bad_status, _, _ = speak_raw("超" * 505)
            self.assertEqual(bad_status, 400)

            # Switching back to cloud stops the local worker process.
            self._post("/api/voice/settings", {"provider": "cloud"})
            self.assertIsNotNone(spawned[-1].poll())

            # Second call for an already-synthesized line hits disk WAV cache (`source == "cache"`).
            self._post("/api/voice/settings", {"provider": "local", "enabled": True, "language": "Chinese"})
            status_hit, body_hit, src_hit = speak_raw("第二句新台词")
            self.assertEqual((status_hit, src_hit, body_hit[:4]), (200, "cache", b"RIFF"))

    def test_17_snapshot_restores_active_match_mood_and_clocks(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp_dir:
            tmp = Path(tmp_dir)
            app1 = BandoriChessApp(PROJECT_ROOT, runtime=tmp, config_path=tmp / "config.json")
            try:
                app1.session.new_game(
                    character=app1.catalog.default,
                    commentary_mode="every_turn",
                    start_fen="rnbqkbnr/pp2pppp/3p4/2p5/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3",
                )
                app1.session.flush_pending_commentary()
                st1 = app1.session.play_user_move("f1", "b5", clocks={"white": 541.5, "black": 588.0})
                app1.session.flush_pending_commentary()
                expected_fen = st1["fen"]
                expected_mood = app1.session.serialize_state()["table_mood"]
                expected_chat_len = len(app1.session.chat_history)
            finally:
                app1.close()

            self.assertTrue((tmp / "active_game.json").is_file())
            self.assertFalse((tmp / "active_game.tmp").exists())
            self.assertTrue(json.loads((tmp / "active_game.json").read_text("utf-8"))["version"])
            app2 = BandoriChessApp(PROJECT_ROOT, runtime=tmp, config_path=tmp / "config.json")
            try:
                restored = app2.session.serialize_state()
                self.assertEqual(restored["fen"], expected_fen)
                self.assertEqual(len(restored["moves"]), 2)
                self.assertEqual(restored["table_mood"], expected_mood)
                self.assertEqual(len(restored["chat_history"]), expected_chat_len)
                self.assertEqual(restored["clocks"], {"white": 541.5, "black": 588.0})
            finally:
                app2.close()

    def test_18_archive_records_mistakes_and_supports_redrill(self):
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "quiet"})
        # Fool's mate setup: 1. f3 e5 2. g4?? (blunder allowing Qh4#)
        self._post("/api/game/move", {"from": "f2", "to": "f3"})
        self._post("/api/game/move", {"from": "g2", "to": "g4"})
        if not self._get("/api/state")["state"]["outcome"]["over"]:
            self._post("/api/game/review")
            self._post("/api/game/resign")

        archive = self._get("/api/archive")
        self.assertGreaterEqual(len(archive["matches"]), 1)
        self.assertGreaterEqual(len(archive["mistakes"]), 1)
        mistake = archive["mistakes"][0]
        self.assertIn(mistake["classification"], ("blunder", "miss", "mistake"))

        drilled = self._post("/api/archive/drill", {
            "match_key": mistake["match_key"],
            "ply": mistake["ply"],
        })["state"]
        self.assertEqual(drilled["fen"], mistake["fen_before"])
        self.assertEqual(drilled["turn"], "white")
        self.assertFalse(drilled["outcome"]["over"])
        msg = self._post("/api/game/commentary")["message"]
        self.assertTrue(msg and msg["text"])

        loaded = self._post("/api/archive/load", {"match_key": mistake["match_key"]})["state"]
        self.assertGreaterEqual(len(loaded["moves"]), 2)

    def test_19_static_asset_cache_refreshes_after_edit(self):
        """Cached static bytes must follow mtime/size changes, not serve stale UI files."""
        from bandori_chess.server import _STATIC_CACHE, _cached_static_file

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            target = Path(tmp) / "asset.js"
            target.write_text("console.log('v1');", encoding="utf-8")
            first, ctype, etag = _cached_static_file(target)
            self.assertEqual(first, b"console.log('v1');")
            self.assertTrue(ctype, "a .js asset should resolve to a mime type")
            self.assertEqual(_cached_static_file(target)[0], first)

            # A different-length edit changes the (mtime_ns, size) signature.
            target.write_text("console.log('version two is longer');", encoding="utf-8")
            second, _, new_etag = _cached_static_file(target)
            self.assertEqual(second, target.read_bytes())
            self.assertNotEqual(second, first)
            self.assertNotEqual(new_etag, etag)
            _STATIC_CACHE.pop(target.resolve(), None)

    def test_20_config_save_is_atomic_and_merges_concurrent_edits(self):
        """fsync-backed save leaves valid JSON, no temp file, and no lost updates."""
        from bandori_chess.settings import ConfigManager

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            path = Path(tmp) / "config.json"
            first = ConfigManager(path).load()
            second = ConfigManager(path).load()
            first.set("user_name", "alice")
            first.save()
            second.set("chess_voice_enabled", True)
            second.save()

            stored = json.loads(path.read_text("utf-8"))
            self.assertEqual(stored["user_name"], "alice")
            self.assertTrue(stored["chess_voice_enabled"])
            self.assertFalse(path.with_suffix(".tmp").exists())
            self.assertEqual(ConfigManager(path).load().get("user_name"), "alice")

    def test_21_responses_declare_nosniff(self):
        for path in ("/api/health", "/", "/app.js"):
            with urllib.request.urlopen(self.base_url + path, timeout=10) as r:
                self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff", path)

    def test_22_uri_cache_save_is_atomic(self):
        from bandori_chess.tts import SiliconFlowVoiceCloner

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            root = Path(tmp)
            cloner = SiliconFlowVoiceCloner(root, root / "config.json", root)
            cloner._uri_cache = {"voice::soyo::abc": "uri-1"}
            cloner._save_uri_cache()

            self.assertFalse((root / "siliconflow_voices.tmp").exists())
            self.assertEqual(cloner._load_uri_cache(), {"voice::soyo::abc": "uri-1"})

    def test_23_oversized_json_body_is_rejected(self):
        req = urllib.request.Request(
            self.base_url + "/api/game/chat",
            data=json.dumps({"text": "x" * (2 * 1024 * 1024)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=15)
        self.assertEqual(exc.exception.code, 413)

    def test_24_sanitize_leaves_caller_body_untouched(self):
        from bandori_chess.llm_api_compat import sanitize_chat_body_for_url

        qwen = {
            "model": "qwen-plus",
            "messages": [{"role": "assistant", "content": "hi", "reasoning_content": "secret"}],
            "enable_thinking": True,
        }
        clean = sanitize_chat_body_for_url(qwen, "https://example.com/v1/chat/completions")
        self.assertNotIn("reasoning_content", clean["messages"][0])
        self.assertEqual(qwen["messages"][0]["reasoning_content"], "secret")
        self.assertIn("enable_thinking", qwen)

        deepseek = {"model": "deepseek-chat", "enable_thinking": True, "messages": []}
        clean_deep = sanitize_chat_body_for_url(deepseek, "https://api.deepseek.com/v1/chat/completions")
        self.assertNotIn("enable_thinking", clean_deep)
        self.assertIn("enable_thinking", deepseek)

    def test_25_static_etag_returns_304(self):
        import http.client

        def request(headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            try:
                conn.request("GET", "/app.js", headers=headers or {})
                resp = conn.getresponse()
                status, etag, body = resp.status, resp.getheader("ETag"), resp.read()
            finally:
                conn.close()
            return status, etag, body

        status, etag, body = request()
        self.assertEqual(status, 200)
        self.assertTrue(etag)
        self.assertTrue(body)
        status, _, body = request({"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertFalse(body)

    def test_26_mp3_duration_cache_avoids_reparse(self):
        from bandori_chess.server import _MP3_DURATION_CACHE, cached_mp3_duration

        payload = b"fake-mp3-payload"
        _MP3_DURATION_CACHE.clear()
        with patch("bandori_chess.server.estimate_mp3_duration", return_value=1.25) as estimate:
            self.assertEqual(cached_mp3_duration(payload), 1.25)
            self.assertEqual(cached_mp3_duration(payload), 1.25)
            self.assertEqual(estimate.call_count, 1)
            self.assertEqual(cached_mp3_duration(b"other"), 1.25)
            self.assertEqual(estimate.call_count, 2)
        _MP3_DURATION_CACHE.clear()

    def test_27_web_model_and_avatar_etag_avoid_re_extraction(self):
        import http.client

        def get_raw(path: str, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            try:
                conn.request("GET", path, headers=headers or {})
                resp = conn.getresponse()
                return resp.status, resp.getheader("ETag"), resp.read()
            finally:
                conn.close()

        # Synthetic model entry so clean CI clones without private/model_New.zip also verify 304 bypass.
        fake_key = "__test_outfit__/sample.motion3.json"
        self.app.web_models.members[fake_key] = b'{"Version":3}'
        self.app.web_models.etags[fake_key] = '"deadbeef-d"'
        self.addCleanup(self.app.web_models.members.pop, fake_key, None)
        self.addCleanup(self.app.web_models.etags.pop, fake_key, None)

        status, etag, body = get_raw("/web-models/" + fake_key)
        self.assertEqual((status, etag, body), (200, '"deadbeef-d"', b'{"Version":3}'))
        with patch.object(self.app.web_models, "read", side_effect=AssertionError("304 must skip ZIP read")):
            status304, etag304, body304 = get_raw("/web-models/" + fake_key, {"If-None-Match": etag})
        self.assertEqual((status304, etag304, body304), (304, '"deadbeef-d"', b""))

        portrait = self.app.catalog.assets / "portraits" / f"{self.player}.png"
        if portrait.is_file():
            p_status, p_etag, p_body = get_raw(f"/api/avatar/{self.player}")
            self.assertEqual(p_status, 200)
            self.assertTrue(p_etag and p_body.startswith(b"\x89PNG"))
            p_304, _, p_empty = get_raw(f"/api/avatar/{self.player}", {"If-None-Match": p_etag})
            self.assertEqual((p_304, p_empty), (304, b""))

    def test_28_tts_cache_pruning_cleans_both_bin_and_wav(self):
        import os
        import time
        from bandori_chess.local_voice import LocalVoice
        from bandori_chess.tts import prune_tts_cache_dir

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            cache = Path(tmp)
            now = time.time()
            expired_wav = cache / "old.wav"
            expired_wav.write_bytes(b"RIFFold")
            os.utime(expired_wav, (now - 86400 * 20, now - 86400 * 20))

            for i in range(6):
                ext = ".wav" if i % 2 == 0 else ".bin"
                f = cache / f"item_{i}{ext}"
                f.write_bytes(b"audio")
                os.utime(f, (now - 10 + i, now - 10 + i))
            keep_note = cache / "keep.tmp"
            keep_note.write_bytes(b"in-flight")

            prune_tts_cache_dir(cache, max_files=4, max_age_sec=86400 * 14)
            remaining = sorted(p.name for p in cache.iterdir() if p.suffix in (".bin", ".wav"))
            self.assertEqual(remaining, ["item_2.wav", "item_3.bin", "item_4.wav", "item_5.bin"])
            self.assertTrue(keep_note.is_file())

            lv = LocalVoice(cache)
            lv.prune_cache(max_files=2, max_age_sec=86400 * 14)
            remaining2 = sorted(p.name for p in cache.iterdir() if p.suffix in (".bin", ".wav"))
            self.assertEqual(remaining2, ["item_4.wav", "item_5.bin"])

    def test_29_mistake_drill_evaluates_attempt_persists_solved_and_skips_rearchive(self):
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "smart"})
        self._post("/api/game/move", {"from": "f2", "to": "f3"})
        self._post("/api/game/move", {"from": "g2", "to": "g4"})
        if not self._get("/api/state")["state"]["outcome"]["over"]:
            self._post("/api/game/review")
            self._post("/api/game/resign")

        archive0 = self._get("/api/archive")
        match_count0 = len(archive0["matches"])
        mistake = next(m for m in archive0["mistakes"] if m["san"] == "g4")
        self.assertFalse(mistake["solved"])

        # Start drill on ply 3 (before 2. g4??)
        drilled = self._post("/api/archive/drill", {
            "match_key": mistake["match_key"],
            "ply": mistake["ply"],
        })["state"]
        self.assertEqual(drilled["drill"]["status"], "active")
        self._post("/api/game/commentary")

        # 1) Repeating the blunder marks the attempt as missed and leaves archive unsolved
        missed = self._post("/api/game/move", {"from": "g2", "to": "g4"})["state"]
        self.assertEqual(missed["drill"]["status"], "missed")
        self.assertFalse(
            next(m for m in self._get("/api/archive")["mistakes"]
                 if m["match_key"] == mistake["match_key"] and m["ply"] == mistake["ply"])["solved"]
        )

        # 2) Takeback resets the drill back to active so the user can retry immediately
        rewound = self._post("/api/archive/drill", {
            "match_key": mistake["match_key"],
            "ply": mistake["ply"],
        })["state"]
        self._post("/api/game/commentary")
        best_uci = rewound["drill"]["best_move_uci"]
        self.assertGreaterEqual(len(best_uci), 4)
        solved_state = self._post("/api/game/move", {
            "from": best_uci[:2],
            "to": best_uci[2:4],
            "promotion": best_uci[4:] if len(best_uci) > 4 else "",
        })["state"]
        self.assertEqual(solved_state["drill"]["status"], "solved")
        praise = self._post("/api/game/commentary")["message"]
        self.assertTrue(praise and praise["text"])

        # Archive reflects solved=True, and finishing the drill snippet does not add a duplicate match
        self._post("/api/game/resign")
        archive1 = self._get("/api/archive")
        self.assertEqual(len(archive1["matches"]), match_count0)
        updated_mistake = next(
            m for m in archive1["mistakes"]
            if m["match_key"] == mistake["match_key"] and m["ply"] == mistake["ply"]
        )
        self.assertTrue(updated_mistake["solved"])

        # Re-saving the original match (e.g. re-running review) preserves solved progress
        orig_entry = self.app.bridge.relationships.get_match(mistake["match_key"])
        for m in orig_entry["mistakes"]:
            m.pop("solved", None)
        self.app.bridge.relationships.save_match(orig_entry)
        preserved = next(
            m for m in self._get("/api/archive")["mistakes"]
            if m["match_key"] == mistake["match_key"] and m["ply"] == mistake["ply"]
        )
        self.assertTrue(preserved["solved"])

    def test_30_clock_timeout_and_incremental_chat_payload(self):
        # 1) Unlimited games cannot flag on time
        self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "time_control": "unlimited",
            "commentary_mode": "quiet",
        })
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self._post("/api/game/timeout", {"side": "white"})
        self.assertEqual(exc.exception.code, 400)

        # 2) Rapid game: user flags -> opponent wins on time & commentary is queued
        self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "time_control": "blitz_3_2",
            "commentary_mode": "quiet",
        })
        self._post("/api/game/move", {"from": "e2", "to": "e4", "clocks": {"white": 12.0, "black": 175.0}})
        chat_payload = self._post("/api/game/chat", {"text": "时间好紧！"})
        self.assertEqual(len(chat_payload["recent_chat"]), 2)
        self.assertEqual([m["role"] for m in chat_payload["recent_chat"]], ["user", "assistant"])

        flagged = self._post("/api/game/timeout", {"side": "white", "clocks": {"white": 0.0, "black": 174.0}})["state"]
        self.assertTrue(flagged["outcome"]["over"])
        self.assertEqual(flagged["outcome"]["winner"], "black")
        self.assertEqual(flagged["outcome"]["reason"], "timeout")
        self.assertEqual(flagged["clocks"]["white"], 0.0)
        self.assertTrue(flagged["has_pending_commentary"])

        # 3) FIDE rule: flagging when opponent only has a bare King is a draw
        self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "time_control": "bullet_1_0",
            "commentary_mode": "quiet",
            "start_fen": "8/8/4k3/8/8/4K3/4Q3/8 w - - 0 1",
        })
        draw_flag = self._post("/api/game/timeout", {"side": "white", "clocks": {"white": 0.0, "black": 35.0}})["state"]
        self.assertTrue(draw_flag["outcome"]["over"])
        self.assertEqual(draw_flag["outcome"]["winner"], "draw")
        self.assertEqual(draw_flag["outcome"]["result"], "1/2-1/2")
        self.assertEqual(draw_flag["outcome"]["reason"], "timeout_insufficient")

    def test_31_cross_match_memory_and_character_head_to_head_stats(self):
        # Play at least 2 plies and resign so a finished match is archived for self.player
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "quiet"})
        self._post("/api/game/move", {"from": "e2", "to": "e4"})
        self._post("/api/game/resign")

        chars = {c["character"]: c for c in self._get("/api/characters")["characters"]}
        entry = chars[self.player]
        self.assertTrue(entry["signature_openings_white"])
        self.assertTrue(entry["signature_openings_black"])
        self.assertGreaterEqual(entry["record"]["games"], 1)
        self.assertGreaterEqual(entry["record"]["losses"], 1)

        # Next game offline greeting recalls previous encounters without polluting board numbers
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "smart"})
        greet = self._post("/api/game/commentary")["message"]
        self.assertIn("盘", greet["text"])

        # LLM system prompt injects 【跨局交手记忆】
        self._post("/api/llm/settings", {"llm_api_url": "http://127.0.0.1:1", "llm_model_id": "mock"})
        try:
            with patch.object(self.app.bridge, "_call_llm_sync", return_value=("多多指教！<ja>よろしくね！</ja>[smile]", "stop")) as call:
                self._post("/api/game/chat", {"text": "还记得我们下过几局吗？"})
                sys_prompt = call.call_args.kwargs["messages"][0]["content"]
                self.assertIn("【跨局交手记忆】", sys_prompt)
        finally:
            self._post("/api/llm/settings", {"llm_api_url": ""})

    def test_32_opening_coach_guides_repertoire_and_flags_deviation(self):
        st0 = self._post("/api/game/new", {
            "character": self.player,
            "user_color": "white",
            "commentary_mode": "smart",
            "opening_coach": True,
        })["state"]
        self.assertTrue(st0["opening_coach"])
        self._post("/api/game/commentary")

        # 1. e4 stays in book, AI replies from opening repertoire
        st1 = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        self.assertNotIn("opening_tip", st1["moves"][0])
        self._post("/api/game/commentary")

        # 2. a4 leaves the main theoretical book lines -> opening coach gently suggests book moves
        st2 = self._post("/api/game/move", {"from": "a2", "to": "a4"})["state"]
        self.assertIn("opening_tip", st2["moves"][2])
        tip_msg = self._post("/api/game/commentary")["message"]
        self.assertTrue(tip_msg and ("谱着" in tip_msg["text"] or "主变" in tip_msg["text"]))

    def test_33_drill_next_chains_unsolved_mistakes_and_takeback_resets_attempt(self):
        # Mark any prior mistakes solved, then archive two deterministic blunders (works identically
        # under Stockfish and PurePythonFallbackEvaluator in clean CI environments).
        for m in self._get("/api/archive")["mistakes"]:
            if not m.get("solved"):
                self.app.bridge.relationships.mark_mistake_solved(m["match_key"], m["ply"], m["best_move_san"])

        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "quiet"})
        for pgn in (
            "1. f3 e5 2. g4 Qh4#",
            "1. e4 e5 2. Qh5 Nc6 3. Qxh7 Rxh7",
        ):
            self._post("/api/game/import_pgn", {"pgn": pgn})
            self._post("/api/game/review")

        unsolved = [m for m in self._get("/api/archive")["mistakes"] if not m.get("solved")]
        self.assertGreaterEqual(len(unsolved), 2)

        # Start first unsolved mistake via drill_next
        step1 = self._post("/api/archive/drill_next", {})
        self.assertFalse(step1["done"])
        self.assertEqual(step1["remaining_unsolved"], len(unsolved))
        first_drill = step1["state"]["drill"]
        first_id = (first_drill["match_key"], first_drill["ply"])

        # Repeat the original blunder on purpose, then verify takeback restores drill.status == "active"
        bad_move = {"from": "h5", "to": "h7"} if first_drill["original_san"] == "Qxh7" else (
            {"from": "g2", "to": "g4"} if first_drill["original_san"] == "g4" else {"from": "f2", "to": "f3"}
        )
        missed = self._post("/api/game/move", bad_move)["state"]
        self.assertEqual(missed["drill"]["status"], "missed")
        rewound = self._post("/api/game/takeback")["state"]
        self.assertEqual(rewound["drill"]["status"], "active")

        # Skip to the OTHER unsolved mistake via drill_next
        step2 = self._post("/api/archive/drill_next", {
            "exclude_match_key": first_id[0],
            "exclude_ply": first_id[1],
        })
        self.assertFalse(step2["done"])
        second_id = (step2["state"]["drill"]["match_key"], step2["state"]["drill"]["ply"])
        self.assertNotEqual(second_id, first_id)

        # Solve all unsolved mistakes, then verify drill_next reports done=True
        for target in unsolved:
            dr = self._post("/api/archive/drill", {"match_key": target["match_key"], "ply": target["ply"]})["state"]
            best = dr["drill"]["best_move_uci"]
            res = self._post("/api/game/move", {
                "from": best[:2],
                "to": best[2:4],
                "promotion": best[4:] if len(best) > 4 else "",
            })["state"]
            self.assertEqual(res["drill"]["status"], "solved")

        done_res = self._post("/api/archive/drill_next", {})
        self.assertTrue(done_res["done"])
        self.assertEqual(done_res["remaining_unsolved"], 0)

    def test_34_per_character_wardrobe_preference_persists_in_db(self):
        cfg_file = self.app.bridge.config_path
        before_bytes = cfg_file.read_bytes() if cfg_file.is_file() else None
        outfits = self.app.web_models.outfits.get("soyo", [])
        chosen = outfits[1]["id"] if len(outfits) >= 2 else ""

        self._post("/api/game/new", {
            "character": self.player,
            "costume": chosen if self.player == "soyo" else "",
            "random_costume": False,
        })
        chars = {c["character"]: c for c in self._get("/api/characters")["characters"]}
        wardrobe = chars[self.player]["record"].get("wardrobe")
        self.assertIsNotNone(wardrobe)
        self.assertFalse(wardrobe["random_costume"])
        if self.player == "soyo" and chosen:
            self.assertEqual(wardrobe["costume"], chosen)
        after_bytes = cfg_file.read_bytes() if cfg_file.is_file() else None
        self.assertEqual(before_bytes, after_bytes, "Wardrobe prefs live in chess.db, never touching config.json")

    def test_35_live_move_deduplicates_engine_searches(self):
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "quiet"})
        with patch.object(self.app.engine, "analyze_multipv", wraps=self.app.engine.analyze_multipv) as spy:
            st1 = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
            first_turn_calls = spy.call_count
            self.assertLessEqual(first_turn_calls, 2, f"Expected <=2 searches per turn, got {first_turn_calls}")

            # Next turn reuses pos2 from turn 1 as pos0, keeping searches <=2 again
            legal_src, targets = next((sq, mv) for sq, mv in st1["legal_moves"].items() if mv)
            self._post("/api/game/move", {"from": legal_src, "to": targets[0]["to"]})
            second_turn_calls = spy.call_count - first_turn_calls
            self.assertLessEqual(second_turn_calls, 2, f"Expected <=2 searches on turn 2, got {second_turn_calls}")

    def test_36_http11_keep_alive_reuses_single_socket_and_caches_config_lore(self):
        import http.client
        from bandori_chess.personas import PersonaCatalog
        from bandori_chess.settings import ConfigManager

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            sock_ids = []
            for path in ("/api/health", "/app.js", "/api/game/review_status"):
                conn.request("GET", path)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.version, 11)
                self.assertEqual(resp.status, 200)
                sock_ids.append(id(conn.sock))
            self.assertEqual(len(set(sock_ids)), 1, "HTTP/1.1 Keep-Alive must reuse the same socket")
        finally:
            conn.close()

        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / ".runtime") as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cfg_path.write_text('{"user_name": "rin"}', encoding="utf-8")
            self.assertEqual(ConfigManager(cfg_path).load().get("user_name"), "rin")
            with patch.object(Path, "read_text", side_effect=AssertionError("unchanged config must hit cache")):
                self.assertEqual(ConfigManager(cfg_path).load().get("user_name"), "rin")
            cfg_path.write_text('{"user_name": "soyo_fan"}', encoding="utf-8")
            self.assertEqual(ConfigManager(cfg_path).load().get("user_name"), "soyo_fan")

            soul_dir = root / "characters" / "lin"
            soul_dir.mkdir(parents=True)
            soul_file = soul_dir / "soul.md"
            soul_file.write_text("v1 lore", encoding="utf-8")
            cat = PersonaCatalog(root, [], {})
            self.assertEqual(cat.lore("lin"), "v1 lore")
            with patch.object(Path, "read_text", side_effect=AssertionError("unchanged lore must hit cache")):
                self.assertEqual(cat.lore("lin"), "v1 lore")
            soul_file.write_text("v2 updated lore", encoding="utf-8")
            self.assertEqual(cat.lore("lin"), "v2 updated lore")

    def test_37_llm_session_pool_retries_on_thinking_rejection_and_routes_proxy(self):
        from types import SimpleNamespace

        self.assertFalse(self.app.bridge._direct_http.trust_env)
        self.assertTrue(self.app.bridge._proxied_http.trust_env)

        bad_400 = SimpleNamespace(status_code=400, json=lambda: {"error": "unknown field"})
        ok_200 = SimpleNamespace(
            status_code=200,
            json=lambda: {"choices": [{"message": {"content": "稳健的一步。[nod]"}, "finish_reason": "stop"}]},
        )
        with (
            patch.object(self.app.bridge._direct_http, "post", side_effect=[bad_400, ok_200]) as direct_post,
            patch.object(self.app.bridge._proxied_http, "post", side_effect=AssertionError("must bypass proxy")),
        ):
            text, finish = self.app.bridge._call_llm_sync(
                api_url="https://api.deepseek.com/v1/chat/completions",
                api_key="sk-test",
                model_id="deepseek-chat",
                api_mode="chat_completions",
                messages=[{"role": "user", "content": "hi"}],
                disable_thinking=True,
            )
            self.assertEqual((text, finish), ("稳健的一步。[nod]", "stop"))
            self.assertEqual(direct_post.call_count, 2)

        with (
            patch.object(self.app.bridge._proxied_http, "post", return_value=ok_200) as proxied_post,
            patch.object(self.app.bridge._direct_http, "post", side_effect=AssertionError("must use proxied pool")),
        ):
            text2, _ = self.app.bridge._call_llm_sync(
                api_url="https://openrouter.ai/api/v1/chat/completions",
                api_key="sk-test",
                model_id="openai/gpt-4o-mini",
                api_mode="chat_completions",
                messages=[{"role": "user", "content": "hi"}],
                disable_thinking=False,
            )
            self.assertEqual(text2, "稳健的一步。[nod]")
            self.assertEqual(proxied_post.call_count, 1)

    def test_38_game_review_reports_progress_and_aborts_immediately_on_new_game(self):
        pgn = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5"
        self._post("/api/game/import_pgn", {"pgn": pgn})
        self.app.session._review_cache.clear()

        orig_analyze = self.app.engine.analyze_multipv
        seen_progress = []
        calls = {"n": 0}

        def hooked_analyze(board, **kwargs):
            calls["n"] += 1
            snap = self.app.session.get_review_progress()
            seen_progress.append(dict(snap))
            if calls["n"] == 2:
                # Start a new game mid-review; review_full_game must stop before searching remaining 11 plies!
                self.app.session.new_game(character=self.player, commentary_mode="quiet", generate_greeting=False)
            return orig_analyze(board, **kwargs)

        with patch.object(self.app.engine, "analyze_multipv", side_effect=hooked_analyze):
            with self.assertRaisesRegex(ValueError, "棋局已变化"):
                self.app.session.run_game_review()

        self.assertTrue(any(p["active"] and p["total"] == 13 for p in seen_progress))
        # new_game() itself makes at most 1 evaluate_position call; review stopped right after call #2!
        self.assertLessEqual(calls["n"], 4)
        self.assertFalse(self._get("/api/game/review_status")["progress"]["active"])

    def test_39_local_voice_warmup_move_cancel_and_direct_addressing(self):
        import subprocess
        from bandori_chess import local_voice

        # 1) warmup_voice() returns False in cloud mode
        self._post("/api/voice/settings", {"provider": "cloud", "enabled": True})
        self.assertFalse(self.app.warmup_voice())

        # 2) warmup_voice() starts worker, sends warmup, gets READY, and keeps worker alive in local mode
        worker_code = (
            "import json, sys\n"
            "out = sys.stdout.buffer\n"
            "for line in sys.stdin.buffer:\n"
            "    msg = json.loads(line)\n"
            "    if msg[0] == 'warmup':\n"
            "        out.write(b'READY\\n'); out.flush()\n"
        )
        spawned = []
        ref = Path(tempfile.NamedTemporaryFile(dir=PROJECT_ROOT / ".runtime", delete=False).name)
        self.addCleanup(ref.unlink, missing_ok=True)
        ref.write_bytes(b"RIFF" + b"\x00" * 44)

        def fake_ensure():
            lv = self.app.local_voice
            if lv.worker and lv.worker.poll() is None:
                return lv.worker
            lv._stop()
            lv.worker = subprocess.Popen(
                [sys.executable, "-I", "-B", "-u", "-c", worker_code],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            spawned.append(lv.worker)
            return lv.worker

        self._post("/api/voice/settings", {"provider": "local", "enabled": True, "language": "Japanese"})
        self.addCleanup(self._post, "/api/voice/settings", {"provider": "cloud"})
        statuses = []
        with (
            patch.object(local_voice, "installed", return_value=True),
            patch.object(self.app.local_voice, "_ensure_worker", side_effect=fake_ensure),
            patch.object(self.app.tts_cloner, "_find_ref_audio", return_value=("r", ref, "参考")),
        ):
            self.assertTrue(self.app.warmup_voice(on_status=statuses.append))
        self.assertTrue(statuses)
        self.assertEqual(len(spawned), 1)
        self.assertIsNone(spawned[0].poll())
        self.app.local_voice.close()

        # 3) POST /api/game/move cancels any in-flight local TTS synthesis
        self._post("/api/game/new", {"character": self.player, "user_color": "white", "commentary_mode": "quiet"})
        with patch.object(self.app.local_voice, "cancel") as cancel_mock:
            self._post("/api/game/move", {"from": "e2", "to": "e4"})
        cancel_mock.assert_called_once()

        # 4) System prompt addresses player as "你" instead of "棋友"
        persona = self.app.catalog.get(self.player)
        board_ctx = {
            "effective_elo": persona.elo,
            "ai_color_zh": "黑方",
            "user_color_zh": "白方",
            "opening_name": "标准开局",
            "opening_eco": "A00",
            "fen": "startpos",
            "pgn_moves_short": "1. e4",
            "material_summary": "子力均势",
            "eval_text": "0.00",
            "ai_win_pct": 50.0,
            "advantage_summary": "势均力敌",
            "best_line_hint": "无",
        }
        p_empty = self.app.bridge._build_chess_system_prompt(self.player, persona, "", board_ctx)
        self.assertNotIn("对手称呼：棋友", p_empty)
        self.assertIn("直接用“你”称呼对方", p_empty)

        p_qiyou = self.app.bridge._build_chess_system_prompt(self.player, persona, "棋友", board_ctx)
        self.assertNotIn("对手称呼：棋友", p_qiyou)
        self.assertIn("直接用“你”称呼对方", p_qiyou)

        p_custom = self.app.bridge._build_chess_system_prompt(self.player, persona, "小明", board_ctx)
        self.assertIn("对手称呼：小明", p_custom)
        self.assertIn("不要叫“棋友”", p_custom)

    def test_40_diagnostics_voice_settings_and_cache_prune(self):
        diag = self._get("/api/diagnostics")
        self.assertEqual(diag["app"], "bandori-chess-web")
        self.assertIsInstance(diag["pid"], int)
        self.assertIn("runtime", diag)
        self.assertIn("tts_cache", diag["runtime"])
        self.assertNotIn("llm_api_key", json.dumps(diag))
        self.assertNotIn("siliconflow_tts_api_key", json.dumps(diag))
        voice = self._get("/api/voice/settings")["voice"]
        self.assertIn("provider", voice)
        self.assertIn("enabled", voice)
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self._post("/api/diagnostics/cache_prune", {"confirm": False})
        self.assertEqual(exc.exception.code, 400)

        cache = self.app.runtime / "tts_cache"
        cache.mkdir(exist_ok=True)
        old = cache / "expired_test.bin"
        fresh = cache / "fresh_test.bin"
        old.write_bytes(b"old")
        fresh.write_bytes(b"fresh")
        import os
        import time
        os.utime(old, (time.time() - 20 * 86400, time.time() - 20 * 86400))
        pruned = self._post("/api/diagnostics/cache_prune", {
            "confirm": True, "max_files": 1, "max_age_days": 14,
        })["diagnostics"]
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertEqual(pruned["runtime"]["tts_cache"]["cloud"]["files"], 1)
        fresh.unlink(missing_ok=True)

    def test_41_advanced_settings_persist_and_validate(self):
        adv = self._get("/api/advanced/settings")["advanced"]
        self.assertEqual(adv["tts_cache_days"], 14)
        self.assertEqual(adv["tts_cache_max_files"], 160)
        self.assertEqual(adv["engine_stockfish_path"], "")
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self._post("/api/advanced/settings", {"engine_stockfish_path": "C:/no-such-stockfish.exe"})
        self.assertEqual(exc.exception.code, 400)
        saved = self._post("/api/advanced/settings", {
            "tts_cache_days": 7, "tts_cache_max_files": 50,
        })["advanced"]
        self.assertEqual(saved["tts_cache_days"], 7)
        self.assertEqual(saved["tts_cache_max_files"], 50)
        diag = self._get("/api/diagnostics")
        self.assertEqual(diag["cache_policy"], {"days": 7, "max_files": 50})
        self.assertEqual(self._get("/api/advanced/settings")["advanced"]["tts_cache_days"], 7)
