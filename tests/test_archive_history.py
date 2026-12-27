"""Headless tests for archive detail, unfinished-game parking and branch forks."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from bandori_chess.game_session import ChessGameSession
from bandori_chess.relationship import Relationships
from bandori_chess.server import BandoriChessApp, create_http_server


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def pick_user_move(state: dict) -> tuple[str, str, str]:
    for src, targets in (state.get("legal_moves") or {}).items():
        for target in targets:
            return src, str(target["to"]), str(target.get("promotion") or "")
    raise AssertionError("no legal user move in state")


class ArchiveHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        runtime = PROJECT_ROOT / ".runtime"
        runtime.mkdir(exist_ok=True)
        tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=runtime)))
        cls.app = BandoriChessApp(PROJECT_ROOT, runtime=tmp, config_path=tmp / "config.json")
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
        with urllib.request.urlopen(self.base_url + path, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _post(self, path: str, payload: dict | None = None) -> dict:
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload or {}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))

    def _new_game(self, **extra):
        body = {
            "character": self.app.catalog.default,
            "user_color": "white",
            "commentary_mode": "quiet",
        }
        body.update(extra)
        return self._post("/api/game/new", body)["state"]

    def test_park_unfinished_detail_and_fork_create_branch(self):
        self._new_game()
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        parent_key = moved["match_key"]
        self.assertEqual(len(moved["moves"]), 2)

        parked = self._post("/api/archive/park_current")
        self.assertTrue(parked["saved"])
        self.assertEqual(parked["state"]["match_key"], parent_key)
        # Parking an already parked game under the same key is idempotent.
        self.assertTrue(self._post("/api/archive/park_current")["saved"])

        archive = self._get("/api/archive?limit=80")
        record = next(m for m in archive["matches"] if m["match_key"] == parent_key)
        self.assertEqual(record["result"], "*")
        self.assertEqual(record["reason_zh"], "中途保存")
        self.assertEqual(record["plies"], 2)
        self.assertEqual(record["source_ply"], 0)
        self.assertEqual(record["forked_from"], "")
        self.assertIn("time_control", record)
        self.assertLessEqual(len(self._get("/api/archive?limit=1")["matches"]), 1)

        detail = self._get(f"/api/archive/detail?match_key={parent_key}")
        self.assertTrue(detail["is_unfinished"])
        self.assertEqual(len(detail["san_moves"]), 2)
        self.assertEqual(detail["san_moves"][0], "e4")
        self.assertEqual(len(detail["moves"]), 2)
        self.assertEqual(len(detail["fens"]), 3)
        self.assertEqual(len(detail["terminal"]), 3)
        self.assertFalse(any(detail["terminal"]))
        self.assertEqual(detail["match"]["match_key"], parent_key)
        self.assertNotIn("moves_json", detail["match"])
        self.assertTrue(detail["pgn"].startswith("[Event "))

        # Fork from the very start: empty board, fresh key, original untouched.
        forked = self._post("/api/archive/fork", {"match_key": parent_key, "ply": 1})["state"]
        self.assertNotEqual(forked["match_key"], parent_key)
        self.assertEqual(forked["forked_from"], parent_key)
        self.assertEqual(forked["source_ply"], 1)
        self.assertFalse(forked["archive_view"])
        self.assertEqual(forked["moves"], [])
        self.assertIsNone(forked["review"])
        self.assertEqual(forked["start_fen"], detail["start_fen"])
        again = self._get(f"/api/archive/detail?match_key={parent_key}")
        self.assertEqual(len(again["moves"]), 2)

        # Fork at ply 2 keeps only 1.e4; the AI is to move and replies immediately.
        forked2 = self._post("/api/archive/fork", {"match_key": parent_key, "ply": 2})["state"]
        self.assertEqual(forked2["forked_from"], parent_key)
        self.assertEqual(forked2["source_ply"], 2)
        self.assertNotEqual(forked2["match_key"], parent_key)
        self.assertNotEqual(forked2["match_key"], forked["match_key"])
        self.assertEqual(forked2["moves"][0]["san"], "e4")
        self.assertGreaterEqual(len(forked2["moves"]), 2)
        self.assertEqual(len(self._get(f"/api/archive/detail?match_key={parent_key}")["moves"]), 2)

    def test_save_current_flag_on_replacement(self):
        self._new_game()
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        first_key = moved["match_key"]
        second = self._post("/api/game/new", {
            "character": self.app.catalog.default,
            "user_color": "white",
            "commentary_mode": "quiet",
            "save_current": True,
        })["state"]
        self.assertNotEqual(second["match_key"], first_key)
        saved = self._get(f"/api/archive/detail?match_key={first_key}")
        self.assertTrue(saved["is_unfinished"])
        self.assertEqual(saved["match"]["result"], "*")
        self.assertEqual(saved["match"]["reason_zh"], "中途保存")

        moved2 = self._post("/api/game/move", {"from": "d2", "to": "d4"})["state"]
        discarded_key = moved2["match_key"]
        self._post("/api/game/new", {
            "character": self.app.catalog.default,
            "user_color": "white",
            "commentary_mode": "quiet",
        })
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get(f"/api/archive/detail?match_key={discarded_key}")
        self.assertEqual(ctx.exception.code, 404)

    def test_archive_review_forks_on_move_or_retry(self):
        self._new_game()
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        parent_key = moved["match_key"]
        self._post("/api/archive/park_current")

        loaded = self._post("/api/archive/load", {"match_key": parent_key})["state"]
        self.assertTrue(loaded["archive_view"])
        self.assertEqual(loaded["match_key"], parent_key)
        self.assertTrue(loaded["review"])
        src, dst, promotion = pick_user_move(loaded)
        played = self._post("/api/game/move", {
            "from": src, "to": dst, "promotion": promotion,
        })["state"]
        self.assertFalse(played["archive_view"])
        self.assertEqual(played["forked_from"], parent_key)
        self.assertEqual(played["source_ply"], 3)
        self.assertNotEqual(played["match_key"], parent_key)
        self.assertEqual(len(self._get(f"/api/archive/detail?match_key={parent_key}")["moves"]), 2)

        # "Retry from here" on an archive view also becomes a new branch.
        loaded2 = self._post("/api/archive/load", {"match_key": parent_key})["state"]
        self.assertTrue(loaded2["archive_view"])
        retried = self._post("/api/game/retry_ply", {"ply": 2})["state"]
        self.assertFalse(retried["archive_view"])
        self.assertEqual(retried["forked_from"], parent_key)
        self.assertEqual(retried["source_ply"], 2)
        self.assertNotEqual(retried["match_key"], parent_key)
        self.assertEqual(len(self._get(f"/api/archive/detail?match_key={parent_key}")["moves"]), 2)

    def test_fork_validation_and_terminal_position(self):
        self._new_game()
        imported = self._post("/api/game/import_pgn", {"pgn": "1. f3 e5 2. g4 Qh4#"})["state"]
        key = imported["match_key"]
        reviewed = self._post("/api/game/review")
        self.assertEqual(reviewed["state"]["match_key"], key)
        detail = self._get(f"/api/archive/detail?match_key={key}")
        self.assertEqual(detail["san_moves"], ["f3", "e5", "g4", "Qh4#"])
        self.assertEqual(len(detail["fens"]), 5)
        self.assertTrue(detail["terminal"][-1])
        self.assertFalse(detail["terminal"][0])
        self.assertFalse(detail["is_unfinished"])

        for bad_ply in (0, 99):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._post("/api/archive/fork", {"match_key": key, "ply": bad_ply})
            self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/archive/fork", {"match_key": key, "ply": 5})  # mate position
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/archive/fork", {"match_key": "missing", "ply": 1})
        self.assertEqual(ctx.exception.code, 400)

        state = self._post("/api/archive/fork", {"match_key": key, "ply": 2})["state"]
        self.assertEqual(state["forked_from"], key)
        self.assertEqual(state["source_ply"], 2)
        self.assertEqual(state["moves"][0]["san"], "f3")
        self.assertEqual(len(self._get(f"/api/archive/detail?match_key={key}")["moves"]), 4)

    def test_legacy_record_without_moves_json_falls_back_to_pgn(self):
        rel = self.app.bridge.relationships
        legacy_key = "legacy000001"
        rel.save_match({
            "match_key": legacy_key,
            "played_at": "2026-01-01 10:00",
            "character": self.app.catalog.default,
            "display_name": "Legacy",
            "user_color": "white",
            "elo": 1200,
            "opening_name": "A00 标准开局",
            "result": "*",
            "winner": "",
            "reason_zh": "中途保存",
            "plies": 2,
            "accuracy": 90.0,
            "start_fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            "pgn": "1. e4 e5 *",
            "mistakes": [],
        })
        detail = self._get(f"/api/archive/detail?match_key={legacy_key}")
        self.assertEqual(detail["san_moves"], ["e4", "e5"])
        self.assertEqual(len(detail["fens"]), 3)
        self.assertEqual(detail["moves"], [])
        self.assertTrue(detail["is_unfinished"])
        state = self._post("/api/archive/fork", {"match_key": legacy_key, "ply": 3})["state"]
        self.assertEqual(state["forked_from"], legacy_key)
        self.assertEqual([m["san"] for m in state["moves"]][:2], ["e4", "e5"])

    def test_unfinished_rows_do_not_skew_character_stats(self):
        rows = [
            {"accuracy": 99.0, "opening_name": "C50 意大利开局", "winner": "",
             "result": "*", "user_color": "white", "played_at": "2026-01-02 10:00",
             "reason_zh": "中途保存", "plies": 2},
            {"accuracy": 80.0, "opening_name": "C50 意大利开局", "winner": "white",
             "result": "1-0", "user_color": "white", "played_at": "2026-01-01 10:00",
             "reason_zh": "将死", "plies": 30},
        ]
        rel = {"affection": 50, "affection_label": "普通", "trust": 50, "familiarity": 20}
        summary = Relationships._summarize_character_rows(rows, rel)
        self.assertEqual(summary["games"], 1)
        self.assertEqual(summary["wins"], 1)
        self.assertEqual(summary["best_accuracy"], 80.0)
        self.assertEqual(summary["favorite_opening"], "C50 意大利开局")
        self.assertEqual(summary["last_match"]["outcome"], "user_win")
        self.assertEqual(summary["last_match"]["played_at"], "2026-01-01 10:00")

    def test_snapshot_restores_branch_metadata_and_archive_view(self):
        self._new_game()
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        parent = moved["match_key"]
        self._post("/api/archive/park_current")
        forked = self._post("/api/archive/fork", {"match_key": parent, "ply": 2})["state"]
        restored = ChessGameSession(
            self.app.catalog, self.app.engine, self.app.bridge,
            snapshot_path=self.app.session.snapshot_path,
        )
        state = restored.serialize_state()
        self.assertEqual(state["forked_from"], parent)
        self.assertEqual(state["source_ply"], 2)
        self.assertFalse(state["archive_view"])
        self.assertEqual(state["match_key"], forked["match_key"])

        self._post("/api/archive/load", {"match_key": parent})
        restored2 = ChessGameSession(
            self.app.catalog, self.app.engine, self.app.bridge,
            snapshot_path=self.app.session.snapshot_path,
        )
        state2 = restored2.serialize_state()
        self.assertTrue(state2["archive_view"])
        self.assertEqual(state2["match_key"], parent)

    def test_fork_greets_the_player_without_an_llm(self):
        self._new_game(commentary_mode="smart")
        moved = self._post("/api/game/move", {"from": "e2", "to": "e4"})["state"]
        parent = moved["match_key"]
        self._post("/api/archive/park_current")
        forked = self._post("/api/archive/fork", {"match_key": parent, "ply": 2})["state"]
        self.assertTrue(forked["has_pending_commentary"])
        message = self._post("/api/game/commentary")["message"]
        self.assertIsNotNone(message)
        self.assertTrue(message["text"])
        self.assertFalse(message["used_llm"])
        self.assertIn("接着", message["text"])


class SchemaMigrationTests(unittest.TestCase):
    def test_old_match_history_schema_is_migrated_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("""CREATE TABLE match_history (
                    match_key TEXT PRIMARY KEY, played_at TEXT, character TEXT, display_name TEXT,
                    user_color TEXT, elo INTEGER, opening_name TEXT, result TEXT, winner TEXT,
                    reason_zh TEXT, plies INTEGER, accuracy REAL, start_fen TEXT, pgn TEXT,
                    mistakes_json TEXT)""")
                db.execute(
                    "INSERT INTO match_history VALUES "
                    "('old1','2025-01-01 00:00','lin','小凛','white',1200,'A00','1-0','white','将死',2,100.0,'fen','1. e4 e5 1-0','[]')"
                )
            rel = Relationships(path)
            with closing(sqlite3.connect(path)) as db:
                cols = {row[1] for row in db.execute("PRAGMA table_info(match_history)")}
            self.assertTrue({
                "moves_json", "forked_from", "source_ply", "time_control",
                "custom_elo", "costume",
            } <= cols)
            item = rel.get_match("old1")
            self.assertEqual(item["pgn"], "1. e4 e5 1-0")
            self.assertEqual(item["moves"], [])
            self.assertEqual(item["forked_from"], "")
            self.assertEqual(item["source_ply"], 0)
            rel.save_match({
                "match_key": "new1", "played_at": "2026-01-02 00:00", "character": "lin",
                "display_name": "小凛", "user_color": "white", "elo": 1200,
                "opening_name": "A00 标准开局", "result": "*", "winner": "",
                "reason_zh": "中途保存", "plies": 1, "accuracy": 95.0, "start_fen": "fen",
                "pgn": "1. e4 *", "mistakes": [],
                "moves": [{"ply": 1, "san": "e4", "uci": "e2e4", "fen_after": "fen2"}],
                "forked_from": "old1", "source_ply": 4, "time_control": "blitz_5_0",
                "custom_elo": 1350, "costume": "casual_spring_01",
            })
            saved = rel.get_match("new1")
            self.assertEqual(saved["forked_from"], "old1")
            self.assertEqual(saved["source_ply"], 4)
            self.assertEqual(saved["time_control"], "blitz_5_0")
            self.assertEqual(saved["custom_elo"], 1350)
            self.assertEqual(saved["costume"], "casual_spring_01")
            self.assertEqual(saved["moves"][0]["san"], "e4")
            archive = rel.list_archive(limit=80)
            listed = next(m for m in archive["matches"] if m["match_key"] == "new1")
            self.assertEqual(listed["forked_from"], "old1")
            self.assertEqual(listed["time_control"], "blitz_5_0")


if __name__ == "__main__":
    unittest.main()
