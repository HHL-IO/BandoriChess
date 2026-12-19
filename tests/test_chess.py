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
            patch.object(local_voice, "on_battery", return_value=False),
            patch("bandori_chess.server.on_battery", return_value=False),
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
