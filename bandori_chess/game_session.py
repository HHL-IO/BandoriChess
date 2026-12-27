"""Stateful Chess Match Session, PGN/FEN Manager, Material Tracker & Live Review Orchestrator."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import io
import json
import os
from pathlib import Path
import random
import threading
from typing import Any
import uuid

import chess
import chess.pgn

from bandori_chess.companion import Companion
from bandori_chess.openings import OPENING_BOOK
from bandori_chess.personas import PersonaCatalog
from bandori_chess.table_mood import TableMood, result_mood, turn_mood
from bandori_chess.review_engine import (
    CLASSIFICATION_META,
    PIECE_VALUES,
    ChessEngineService,
    cp_to_win_pct,
    format_eval_text,
    lines_to_eval_dict,
)


PIECE_SYMBOLS = {
    chess.PAWN: "p",
    chess.KNIGHT: "n",
    chess.BISHOP: "b",
    chess.ROOK: "r",
    chess.QUEEN: "q",
}
STARTING_COUNTS = {chess.PAWN: 8, chess.KNIGHT: 2, chess.BISHOP: 2, chess.ROOK: 2, chess.QUEEN: 1}

# Fixed search depth for game review. A fixed depth (rather than a wall-clock limit)
# keeps the same game graded identically every time; a time limit made the scores
# depend on machine load, so importing the same PGN twice gave different accuracies.
IMPORT_REVIEW_DEPTH = 10
REVIEW_DEPTH = 12


def compute_captured_and_material(board: chess.Board) -> dict[str, Any]:
    """Return captured pieces captured BY White and BY Black plus material diff."""
    captured_by_white: list[str] = []
    captured_by_black: list[str] = []
    white_score = 0
    black_score = 0

    for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN):
        w_cnt = len(board.pieces(pt, chess.WHITE))
        b_cnt = len(board.pieces(pt, chess.BLACK))
        white_score += w_cnt * (PIECE_VALUES[pt] // 100)
        black_score += b_cnt * (PIECE_VALUES[pt] // 100)
        sym = PIECE_SYMBOLS[pt]
        # Missing black pieces were captured by White (ignoring rare promotions clamp >=0)
        for _ in range(max(0, STARTING_COUNTS[pt] - b_cnt)):
            captured_by_white.append(sym)
        for _ in range(max(0, STARTING_COUNTS[pt] - w_cnt)):
            captured_by_black.append(sym.upper())

    diff = white_score - black_score
    return {
        "captured_by_white": captured_by_white,
        "captured_by_black": captured_by_black,
        "white_material_adv": max(0, diff),
        "black_material_adv": max(0, -diff),
        "net_white": diff,
    }


def legal_moves_map(board: chess.Board) -> dict[str, list[dict[str, Any]]]:
    res: dict[str, list[dict[str, Any]]] = {}
    for m in board.legal_moves:
        src = chess.square_name(m.from_square)
        dst = chess.square_name(m.to_square)
        promo = chess.piece_symbol(m.promotion) if m.promotion else ""
        res.setdefault(src, []).append(
            {
                "to": dst,
                "uci": m.uci(),
                "promotion": promo,
                "is_capture": board.is_capture(m),
            }
        )
    return res


class ChessGameSession:
    def __init__(
        self,
        catalog: PersonaCatalog,
        engine: ChessEngineService,
        bridge: Companion,
        *,
        snapshot_path: Path | None = None,
    ) -> None:
        self.catalog = catalog
        self.engine = engine
        self.bridge = bridge
        self.snapshot_path = snapshot_path
        self._lock = threading.RLock()

        self.character = catalog.default
        self.costume = ""
        self.costume_name = ""
        self.random_costume = False
        self._match_key = uuid.uuid4().hex[:12]
        self._match_started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.clocks: dict[str, float] | None = None
        self.user_color: chess.Color = chess.WHITE
        self.custom_elo: int | None = None
        self.time_control: str = "rapid_10_0"
        self.commentary_mode: str = "smart"  # smart | every_turn | quiet
        self.opening_coach: bool = False
        self._last_opening_tip: str = ""
        self.start_fen: str = chess.STARTING_FEN
        self.board: chess.Board = chess.Board()
        self.move_records: list[dict[str, Any]] = []
        self.chat_history: list[dict[str, Any]] = []
        # Position analyses reused across repeated reviews of the same game, keyed by FEN.
        self._review_cache: dict[str, Any] = {}
        # Live turn MultiPV cache so pos2 of turn N serves as pos0 of turn N+1 without re-searching.
        self._live_lines_cache: dict[str, list[dict[str, Any]]] = {}
        self.latest_eval: dict[str, Any] = {
            "white_cp": 20,
            "white_mate": None,
            "eval_text": "+0.20",
            "white_win_pct": 51.8,
            "best_move_uci": "e2e4",
            "best_move_san": "e4",
            "pv_san": ["e4", "e5", "Nf3"],
        }
        self.custom_result: dict[str, Any] | None = None  # resign / agreed draw / timeout
        self.drill_target: dict[str, Any] | None = None
        self.last_review: dict[str, Any] | None = None
        self._review_progress: dict[str, Any] = {"active": False, "done": 0, "total": 0, "revision": -1}
        self.pending_commentary: dict[str, Any] | None = None
        self._moods: dict[int, TableMood] = {}
        self._revision = 0
        self._forked_from = ""
        self._source_ply = 0
        # Non-empty while the session mirrors an archived match for review only.
        # Any mutating operation forks a fresh branch under a new match key first
        # so the original archive record can never be overwritten by accident.
        self._archive_view_key = ""

        if not self._load_snapshot_unlocked():
            self.new_game(character=self.character)

    def new_game(
        self,
        *,
        character: str = "",
        costume: str = "",
        random_costume: bool = False,
        user_color: str = "white",
        custom_elo: int | None = None,
        time_control: str = "rapid_10_0",
        commentary_mode: str = "smart",
        opening_coach: bool = False,
        persist_wardrobe: bool = False,
        start_fen: str = "",
        generate_greeting: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            persona = self.catalog.get(character or self.catalog.default)
            choices = self.catalog.costumes(persona.character)
            if random_costume and choices:
                costume = random.choice(list(choices))
            elif random_costume or (costume and costume not in choices):
                raise ValueError("该角色没有这套服装，请重新选择")
            costume = costume or next(iter(choices), "")
            self.costume = costume
            self.costume_name = choices.get(costume, "")
            self.random_costume = random_costume
            self.character = persona.character
            if persist_wardrobe:
                self.bridge.relationships.save_wardrobe_pref(
                    persona.character, "" if random_costume else costume, random_costume
                )
            if user_color == "random":
                self.user_color = random.choice([chess.WHITE, chess.BLACK])
            else:
                self.user_color = chess.BLACK if str(user_color).lower() == "black" else chess.WHITE

            self.custom_elo = int(custom_elo) if custom_elo and int(custom_elo) >= 400 else None
            self.time_control = str(time_control or "rapid_10_0")
            self.commentary_mode = commentary_mode if commentary_mode in ("smart", "every_turn", "quiet") else "smart"
            self.opening_coach = bool(opening_coach)
            self._last_opening_tip = ""

            fen_to_use = str(start_fen or "").strip() or chess.STARTING_FEN
            try:
                self.board = chess.Board(fen_to_use)
                self.start_fen = fen_to_use
            except ValueError:
                self.board = chess.Board()
                self.start_fen = chess.STARTING_FEN

            self.move_records = []
            self._moods: dict[int, TableMood] = {}
            self._revision += 1
            self._match_key = uuid.uuid4().hex[:12]
            self._match_started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self._forked_from = ""
            self._source_ply = 0
            self._archive_view_key = ""
            self.clocks = None
            self.chat_history = []
            self._review_cache = {}
            self._live_lines_cache = {}
            self.custom_result = None
            self.drill_target = None
            self.last_review = None
            self.pending_commentary = None
            self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.05, depth=10)
            self._cache_live_lines_unlocked(self.board.fen(), self.latest_eval.get("lines"))

            # If AI plays first (e.g. user chose Black), execute AI's opening move right away
            ai_color = not self.user_color
            if not self.board.is_game_over() and self.board.turn == ai_color:
                ai_rec, pos2_lines = self._play_ai_turn_unlocked(
                    pre_lines=self._live_lines_cache.get(self.board.fen())
                )
                if pos2_lines and not self.is_finished():
                    self.latest_eval = lines_to_eval_dict(self.board, pos2_lines)

            if generate_greeting:
                coach_intro = ""
                if self.opening_coach:
                    sig_ecos = (
                        persona.preferred_ecos_white
                        if ai_color == chess.WHITE
                        else persona.preferred_ecos_black
                    )
                    sig_desc = OPENING_BOOK.describe_ecos(sig_ecos)
                    sig_names = " / ".join(f"{x['eco']} {x['name_zh']}" for x in sig_desc)
                    if sig_names:
                        coach_intro = f"本局开启了你的【拿手开局陪练模式】（你擅长：{sig_names}），请顺带热情邀请用户一起走你拿手的开局体系！"
                self.pending_commentary = {
                    "type": "greeting",
                    "event_key": "greeting",
                    "prompt": (
                        f"新的一局国际象棋开始了！你执{'白先行并刚刚走出了第一步 ' + self.move_records[-1]['san'] if self.move_records else ('白' if ai_color == chess.WHITE else '黑')}，"
                        f"用户执{'白' if self.user_color == chess.WHITE else '黑'}。{coach_intro}请用符合你性格的台词向用户打个开局招呼吧！"
                    ),
                }
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def play_user_move(self, from_sq: str, to_sq: str, promotion: str = "", clocks: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self.is_finished():
                raise ValueError("当前对局已结束，请开启新对局或重下关键步")
            if self.board.turn != self.user_color:
                raise ValueError("当前不是你的回合")
            self._accept_clocks_unlocked(clocks)
            if self._archive_view_key:
                # Playing from a loaded archive silently starts a new branch.
                self._fork_in_place_unlocked(source_ply=len(self.move_records) + 1)

            uci = f"{from_sq.strip().lower()}{to_sq.strip().lower()}"
            if promotion:
                uci += promotion.strip().lower()[0]
            else:
                # Auto-queen only if client omitted promotion on pawn reaching 8th/1st rank
                try:
                    src = chess.parse_square(from_sq.strip().lower())
                    dst = chess.parse_square(to_sq.strip().lower())
                    piece = self.board.piece_at(src)
                    if piece and piece.piece_type == chess.PAWN and chess.square_rank(dst) in (0, 7):
                        uci += "q"
                except ValueError:
                    pass

            move = chess.Move.from_uci(uci)
            if move not in self.board.legal_moves:
                raise ValueError(f"非法着法: {uci}")

            prev_len = len(self.move_records)
            opening_book_opts: list[dict[str, str]] = []
            if self.opening_coach and prev_len < 12 and self.start_fen == chess.STARTING_FEN:
                persona_cur = self.catalog.get(self.character)
                pref_ecos = persona_cur.preferred_ecos_white + persona_cur.preferred_ecos_black
                opening_book_opts = OPENING_BOOK.suggest_book_continuations(self.board, pref_ecos)

            prev_opp_err = bool(
                self.move_records
                and self.move_records[-1]["classification"] in ("mistake", "blunder")
            )
            pos0_fen = self.board.fen()
            pos0_lines = self._live_lines_cache.get(pos0_fen)
            if not pos0_lines:
                pos0_lines = self.engine.analyze_multipv(self.board, multipv=3, time_limit=0.06, depth=11)
                self._cache_live_lines_unlocked(pos0_fen, pos0_lines)

            pos1_board = self.board.copy()
            pos1_board.push(move)
            ai_choice: dict[str, Any] | None = None
            if not pos1_board.is_game_over() and pos1_board.turn != self.user_color:
                persona_ai = self.catalog.get(self.character)
                rel_ai = self.bridge.get_relationship_snapshot(self.character)
                ai_choice = self.engine.choose_persona_move(
                    pos1_board,
                    persona_ai,
                    custom_elo=self.custom_elo,
                    relationship_state=rel_ai,
                    force_repertoire=self.opening_coach,
                    include_eval=False,
                )
            pos1_lines = (ai_choice or {}).get("pre_lines")
            if not pos1_lines:
                pos1_lines = self.engine.analyze_multipv(pos1_board, multipv=3, time_limit=0.05, depth=11)
            self._cache_live_lines_unlocked(pos1_board.fen(), pos1_lines)

            user_cls = self.engine.classify_move(
                self.board,
                move,
                pre_lines=pos0_lines,
                post_lines=pos1_lines,
                prev_move_was_opponent_error=prev_opp_err,
                time_limit=0.06,
                depth=11,
            )
            self.board.push(move)
            self._revision += 1
            self.move_records.append(user_cls)
            self.last_review = None

            opening_coach_commentary = None
            if opening_book_opts:
                in_book = any(o["uci"] == move.uci() for o in opening_book_opts) or OPENING_BOOK.is_book_position(self.board)
                if not in_book and user_cls["classification"] != "brilliant":
                    examples = " 或 ".join(
                        f"`{o['san']}`（{o['eco']} {o['name_zh']}）" for o in opening_book_opts[:2]
                    )
                    plain_examples = " 或 ".join(
                        f"{o['san']}（{o['eco']} {o['name_zh']}）" for o in opening_book_opts[:2]
                    )
                    self._last_opening_tip = (
                        f"刚才第 {user_cls['ply']} 手走 {user_cls['san']} 已经离开理论谱着啦；"
                        f"如果要顺着主变练习，这里常见谱着是 {plain_examples}。"
                    )
                    user_cls["opening_tip"] = self._last_opening_tip
                    if self.commentary_mode != "quiet":
                        opening_coach_commentary = {
                            "type": "opening_coach",
                            "event_key": "opening_coach",
                            "prompt": (
                                f"当前处于【拿手开局陪练模式】。用户刚刚在第 {user_cls['ply']} 手走出了 `{user_cls['san']}`，离开了开局主变谱着；"
                                f"在这个位置，理论谱着通常推荐走 {examples}。请结合你的随后回招与角色性格，温柔自然地提醒他主变谱着下法与战略意图（1～2句话）！"
                            ),
                        }
                else:
                    self._last_opening_tip = ""
            else:
                self._last_opening_tip = ""

            ai_rec = None
            pos2_lines = None
            if not self.is_finished() and self.board.turn != self.user_color:
                ai_rec, pos2_lines = self._play_ai_turn_unlocked(choice=ai_choice, pre_lines=pos1_lines)

            if self.move_records:
                if pos2_lines and not self.is_finished():
                    self.latest_eval = lines_to_eval_dict(self.board, pos2_lines)
                elif not self.is_finished():
                    self.latest_eval = lines_to_eval_dict(self.board, pos1_lines)
                else:
                    last = self.move_records[-1]
                    self.latest_eval = {
                        "white_cp": last["white_cp"],
                        "white_mate": last["white_mate"],
                        "eval_text": last["eval_text"],
                        "white_win_pct": last["white_win_pct"],
                        "best_move_uci": "",
                        "best_move_san": "",
                        "pv_san": last.get("pv_san") or [],
                    }

            drill_commentary = None
            if prev_len == 0 and self.drill_target and self.drill_target.get("status") == "active":
                drill_commentary = self._evaluate_drill_attempt_unlocked(user_cls, ai_rec)

            if ai_rec and not self.is_finished():
                n = len(self.move_records)
                if drill_commentary and self.drill_target and self.drill_target.get("status") == "solved":
                    self._moods[n] = TableMood(
                        "赞叹", "smile", 3, "对方刚刚攻克了之前的错题，真心替他开心。",
                        "surprised", "smile", "admire",
                    )
                else:
                    self._moods[n] = turn_mood(
                        self.catalog.get(self.character), self._moods.get(n - 2, TableMood()),
                        user_cls, ai_rec, self.move_records[-4] if n >= 4 else None,
                        self.move_records[-3] if n >= 3 else None, n // 2,
                    )
            self.pending_commentary = (
                drill_commentary
                if (drill_commentary and not self.is_finished())
                else opening_coach_commentary
                if (opening_coach_commentary and not self.is_finished())
                else self._decide_turn_commentary_unlocked(user_cls, ai_rec)
            )
            if self.is_finished():
                self._archive_match_unlocked()
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def _table_mood(self, outcome: dict) -> TableMood:
        if outcome["over"]:
            return result_mood(outcome, "white" if self.user_color == chess.WHITE else "black")
        return self._moods.get(len(self.move_records), TableMood())

    def _rewind_moods(self) -> None:
        self._moods = {n: mood for n, mood in self._moods.items() if n <= len(self.move_records)}

    def _cache_live_lines_unlocked(self, fen: str, lines: list[dict[str, Any]] | None) -> None:
        if not fen or not lines:
            return
        if len(self._live_lines_cache) >= 24 and fen not in self._live_lines_cache:
            self._live_lines_cache.pop(next(iter(self._live_lines_cache)))
        self._live_lines_cache[fen] = lines

    def _play_ai_turn_unlocked(
        self,
        *,
        choice: dict[str, Any] | None = None,
        pre_lines: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if choice is None:
            persona = self.catalog.get(self.character)
            rel = self.bridge.get_relationship_snapshot(self.character)
            choice = self.engine.choose_persona_move(
                self.board,
                persona,
                custom_elo=self.custom_elo,
                relationship_state=rel,
                force_repertoire=self.opening_coach,
                pre_lines=pre_lines,
                include_eval=False,
            )
        ai_pre_lines = pre_lines or choice.get("pre_lines")
        if not ai_pre_lines:
            ai_pre_lines = self.engine.analyze_multipv(self.board, multipv=3, time_limit=0.05, depth=10)
        self._cache_live_lines_unlocked(self.board.fen(), ai_pre_lines)

        ai_move: chess.Move = choice["move"]
        after_ai = self.board.copy()
        after_ai.push(ai_move)
        pos2_lines = self.engine.analyze_multipv(after_ai, multipv=3, time_limit=0.05, depth=10)
        self._cache_live_lines_unlocked(after_ai.fen(), pos2_lines)

        prev_opp_err = bool(
            self.move_records
            and self.move_records[-1]["classification"] in ("mistake", "blunder")
        )
        ai_cls = self.engine.classify_move(
            self.board,
            ai_move,
            pre_lines=ai_pre_lines,
            post_lines=pos2_lines,
            prev_move_was_opponent_error=prev_opp_err,
            time_limit=0.05,
            depth=10,
        )
        self.board.push(ai_move)
        self.move_records.append(ai_cls)
        return ai_cls, pos2_lines

    def _decide_turn_commentary_unlocked(
        self,
        user_rec: dict[str, Any],
        ai_rec: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        status = self.game_outcome_dict()
        u_cls = user_rec["classification"]
        u_san = user_rec["san"]
        u_lbl = user_rec["label_zh"]

        if status["over"]:
            winner = status["winner"]
            user_side = "white" if self.user_color == chess.WHITE else "black"
            if winner == user_side:
                ekey = "user_win"
                prompt = f"对局结束！用户刚刚走出 {u_san}，以【{status['reason_zh']}】战胜了你！请用你的角色性格发表败北感言或祝贺（或傲娇不服输）。"
            elif winner in ("white", "black"):
                ekey = "ai_win"
                ai_san = ai_rec["san"] if ai_rec else ""
                prompt = f"对局结束！你走出 {ai_san}，以【{status['reason_zh']}】赢得了胜利！请用你的角色性格回应这场胜利。"
            else:
                ekey = "draw"
                prompt = f"对局结束！双方以【{status['reason_zh']}】弈成和棋。请用你的角色性格点评这盘平局。"
            return {"type": "game_over", "event_key": ekey, "prompt": prompt}

        if self.commentary_mode == "quiet":
            return None

        notable_cls_map = {
            "brilliant": "brilliant_user",
            "great": "great_user",
            "inaccuracy": "inaccuracy_user",
            "mistake": "mistake_user",
            "miss": "inaccuracy_user",
            "blunder": "blunder_user",
        }
        ai_san = ai_rec["san"] if ai_rec else ""
        ai_chk = bool(ai_rec and ai_rec.get("gives_check"))
        ai_cap = bool(ai_rec and ai_rec.get("is_capture"))
        turn = len(self.move_records) // 2
        prev_ai = self.move_records[-3] if ai_rec and len(self.move_records) >= 3 else {}

        should_speak = (
            self.commentary_mode == "every_turn"
            or u_cls in ("brilliant", "great", "mistake", "miss", "blunder")
            or (ai_chk and not prev_ai.get("gives_check"))
            or (u_cls == "inaccuracy" and turn % 2 == 0)
            or (ai_cap and turn % 3 == 0)
            or turn in (1, 6, 12, 18)
        )
        if not should_speak:
            return None

        if u_cls in notable_cls_map:
            ekey = notable_cls_map[u_cls]
        elif ai_chk:
            ekey = "ai_check"
        elif ai_cap:
            ekey = "ai_capture"
        else:
            ekey = "good_user"

        best_note = (
            f"（其实当时用户更好的走法是 {user_rec['best_move_san']}）"
            if u_cls in ("inaccuracy", "mistake", "miss", "blunder")
            and user_rec.get("best_move_san")
            and user_rec["best_move_san"] != u_san
            else ""
        )
        ai_note = (
            f"随后你回应了 {ai_san}{'（将军！）' if ai_chk else ('（吃子）' if ai_cap else '')}。"
            if ai_rec
            else ""
        )
        prompt = (
            f"用户刚刚走出了 {u_san}，引擎判定这一步属于【{u_lbl} ({user_rec['badge']})】{best_note}。"
            f"{ai_note}请结合当前棋盘局势和你的性格对用户说 1～2 句话！"
        )
        return {"type": "turn", "event_key": ekey, "prompt": prompt}

    def flush_pending_commentary(self) -> dict[str, Any] | None:
        with self._lock:
            pending = self.pending_commentary
            self.pending_commentary = None
            if not pending:
                return None
            character = self.character
            board_ctx = self.build_llm_board_context()
            history_copy = list(self.chat_history)

        reply = self.bridge.generate_chess_dialogue(
            character=character,
            board_context=board_ctx,
            chat_history=history_copy,
            trigger_prompt=pending["prompt"],
            fallback_event_key=pending["event_key"],
        )
        with self._lock:
            if (board_ctx["revision"] != self._revision
                    or len(history_copy) != len(self.chat_history) or self.pending_commentary is not None):
                return None
            return self._append_assistant_message(reply, board_ctx, badge=pending.get("event_key", ""))

    def chat_with_girl(self, user_text: str) -> dict[str, Any]:
        clean_user = str(user_text or "").strip()
        if not clean_user:
            raise ValueError("消息不能为空")

        with self._lock:
            character = self.character
            self.chat_history.append(
                {
                    "id": len(self.chat_history) + 1,
                    "role": "user",
                    "sender": "你",
                    "text": clean_user,
                    "raw_content": clean_user,
                    "time": datetime.now().strftime("%H:%M"),
                }
            )
            board_ctx = self.build_llm_board_context()
            history_copy = list(self.chat_history[:-1])

        reply = self.bridge.generate_chess_dialogue(
            character=character,
            board_context=board_ctx,
            chat_history=history_copy,
            trigger_prompt=f"用户在棋桌旁对你说：「{clean_user}」\n请结合当前棋局情况与你的角色设定自然回复用户。",
            fallback_event_key="good_user",
            user_chat_text=clean_user,
        )
        return self._append_assistant_message(reply, board_ctx)

    def coach_explain_ply(self, ply: int) -> dict[str, Any]:
        with self._lock:
            idx = int(ply) - 1
            if idx < 0 or idx >= len(self.move_records):
                raise ValueError("未找到对应的回合步数")
            rec = dict(self.move_records[idx])
            character = self.character
            board_ctx = self.build_llm_board_context()
            board_ctx["last_user_move"] = rec
            history_copy = list(self.chat_history)
            mover_who = "用户" if (
                (rec["mover"] == "white" and self.user_color == chess.WHITE)
                or (rec["mover"] == "black" and self.user_color == chess.BLACK)
            ) else "你（少女自己）"

        pv_str = " -> ".join(rec.get("pv_san") or []) or rec.get("best_move_san", "")
        prompt = (
            f"用户请你复盘讲解第 {rec['ply']} 手（{mover_who}走的 `{rec['san']}`）。\n"
            f"- 复盘评级：【{rec['label_zh']} {rec['badge']}】（单步准确度 {rec['accuracy']}%，胜率波动 -{rec['win_loss']}%）\n"
            f"- 当时盘面最佳着法：`{rec['best_move_san']}`，参考后续变化：`{pv_str}`\n"
            "请用你本人的角色语气，生动清晰地为他讲解这一步棋好在哪里或错在哪里，以及如果走最佳着法会有什么战略/战术效果（2～4句话）。"
        )
        reply = self.bridge.generate_chess_dialogue(
            character=character,
            board_context=board_ctx,
            chat_history=history_copy,
            trigger_prompt=prompt,
            fallback_event_key="coach_review",
        )
        return self._append_assistant_message(reply, board_ctx, badge=f"复盘 #{rec['ply']}")

    def request_hint(self) -> dict[str, Any]:
        with self._lock:
            if self.is_finished():
                raise ValueError("对局已结束")
            ev = self.engine.evaluate_position(self.board, time_limit=0.10, depth=13)
            self.latest_eval = ev
            self._cache_live_lines_unlocked(self.board.fen(), ev.get("lines"))
            character = self.character
            board_ctx = self.build_llm_board_context()
            history_copy = list(self.chat_history)

        best_san = ev.get("best_move_san", "")
        best_uci = ev.get("best_move_uci", "")
        pv_str = " ".join(ev.get("pv_san") or [])
        prompt = (
            f"用户在当前局面请求你的下棋提示！幕后引擎分析的最佳一手是 `{best_san}`（后续思路 `{pv_str}`）。"
            "请用你自己的性格口吻给他一点贴心或傲娇的战术提示（可以直接点出或巧妙暗示这步棋的目的，1～2句话）。"
        )
        reply = self.bridge.generate_chess_dialogue(
            character=character,
            board_context=board_ctx,
            chat_history=history_copy,
            trigger_prompt=prompt,
            fallback_event_key="hint",
        )
        msg = self._append_assistant_message(reply, board_ctx, badge="💡 提示")
        return {
            "best_move_uci": best_uci,
            "best_move_san": best_san,
            "pv_san": ev.get("pv_san") or [],
            "message": msg,
        }

    def takeback(self) -> dict[str, Any]:
        with self._lock:
            if not self.move_records:
                raise ValueError("还没有走棋，无法悔棋")
            if self._archive_view_key:
                self._fork_in_place_unlocked(source_ply=len(self.move_records) + 1)
            self._revision += 1
            self.custom_result = None
            self.last_review = None
            self._last_opening_tip = ""
            # Pop until it's user's turn again (usually 2 plies, or 1 ply if AI hadn't moved)
            popped = 0
            while self.move_records and (popped == 0 or self.board.turn != self.user_color):
                self.board.pop()
                self.move_records.pop()
                popped += 1
                if popped >= 2:
                    break
            self._rewind_moods()
            if self.drill_target and not self.move_records:
                self.drill_target = {**self.drill_target, "status": "active", "played_san": ""}
            self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.05, depth=10)
            self._cache_live_lines_unlocked(self.board.fen(), self.latest_eval.get("lines"))
            self.pending_commentary = {
                "type": "takeback",
                "event_key": "takeback",
                "prompt": "用户刚刚请求悔了一步棋，想重新思考走法。请用你的性格对他的悔棋吐槽或温柔回应一句！",
            }
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def retry_from_ply(self, ply: int) -> dict[str, Any]:
        """Rewind the live game right before `ply` (1-indexed) so the user can retry a mistake!"""
        with self._lock:
            target_keep = max(0, int(ply) - 1)
            if target_keep >= len(self.move_records):
                raise ValueError("无效的重下步数")
            if self._archive_view_key:
                # "Retry from here" on an archived game becomes a new branch.
                self._fork_in_place_unlocked(source_ply=max(1, int(ply)))
            self._revision += 1
            self.pending_commentary = None
            self.custom_result = None
            self.last_review = None
            self._last_opening_tip = ""
            while len(self.move_records) > target_keep:
                self.board.pop()
                self.move_records.pop()
            # `user_color` is the side the user picked and must never change behind
            # their back. If the rewound position has the AI on move (the user asked
            # to retry an AI move), step back one more ply so the user gets to move
            # again instead of quietly handing them the other side.
            while self.move_records and self.board.turn != self.user_color:
                self.board.pop()
                self.move_records.pop()
            self._rewind_moods()
            if self.drill_target and not self.move_records:
                self.drill_target = {**self.drill_target, "status": "active", "played_san": ""}
            # Still the AI's turn only if the user plays Black and we rewound to the
            # very start; in that case let the AI open the game, as new_game() does.
            if not self.board.is_game_over() and self.board.turn != self.user_color:
                self._play_ai_turn_unlocked()
            self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.05, depth=10)
            self._cache_live_lines_unlocked(self.board.fen(), self.latest_eval.get("lines"))
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def resign(self) -> dict[str, Any]:
        with self._lock:
            if not self.is_finished():
                if self._archive_view_key:
                    self._fork_in_place_unlocked(source_ply=len(self.move_records) + 1)
                self._revision += 1
                ai_side = "black" if self.user_color == chess.WHITE else "white"
                self.custom_result = {
                    "over": True,
                    "winner": ai_side,
                    "result": "0-1" if self.user_color == chess.WHITE else "1-0",
                    "reason": "resignation",
                    "reason_zh": "认输",
                }
                self.pending_commentary = {
                    "type": "resign",
                    "event_key": "ai_win",
                    "prompt": "用户主动投子认输了！请用你的角色性格回应这场胜利，可以鼓励他或邀请他一起复盘。",
                }
                self._archive_match_unlocked()
                self._save_snapshot_unlocked()
            return self.serialize_state()

    def claim_timeout(self, side: str, clocks: dict[str, Any] | None = None) -> dict[str, Any]:
        flagged = str(side or "").strip().lower()
        if flagged not in ("white", "black"):
            raise ValueError("无效的超时方")
        with self._lock:
            if self.time_control == "unlimited":
                raise ValueError("不限时对局不会超时")
            if self.is_finished():
                return self.serialize_state()
            if self._archive_view_key:
                self._fork_in_place_unlocked(source_ply=len(self.move_records) + 1)
            self._accept_clocks_unlocked(clocks)
            if self.clocks is None:
                self.clocks = {"white": 0.0, "black": 0.0}
            self.clocks[flagged] = 0.0

            flagged_color = chess.WHITE if flagged == "white" else chess.BLACK
            opp_color = not flagged_color
            self._revision += 1
            if self.board.has_insufficient_material(opp_color):
                self.custom_result = {
                    "over": True,
                    "winner": "draw",
                    "result": "1/2-1/2",
                    "reason": "timeout_insufficient",
                    "reason_zh": "超时（对方子力不足判和）",
                }
                self.pending_commentary = {
                    "type": "timeout_draw",
                    "event_key": "draw",
                    "prompt": "一方棋钟走完超时，但另一方盘面子力不足以将死，按规则判为和棋！请用你的角色性格轻松点评这盘戏剧性的平局（1～2句话）。",
                }
            else:
                winner_side = "white" if opp_color == chess.WHITE else "black"
                user_flagged = flagged_color == self.user_color
                self.custom_result = {
                    "over": True,
                    "winner": winner_side,
                    "result": "1-0" if winner_side == "white" else "0-1",
                    "reason": "timeout",
                    "reason_zh": "超时判负" if user_flagged else "对手超时",
                }
                if user_flagged:
                    self.pending_commentary = {
                        "type": "timeout",
                        "event_key": "ai_win",
                        "prompt": "时间到啦！用户的棋钟归零超时判负。请用你的角色性格温柔安慰或俏皮调侃一句，并邀请他复盘或换个更宽裕的时间控制再下一局（1～2句话）。",
                    }
                else:
                    self.pending_commentary = {
                        "type": "timeout",
                        "event_key": "user_win",
                        "prompt": "糟糕，你的棋钟走完超时了，用户赢得了胜利！请用你的角色性格懊恼或害羞地承认自己思考太入迷忘了看钟（1～2句话）。",
                    }
            self._archive_match_unlocked()
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def offer_draw(self) -> dict[str, Any]:
        with self._lock:
            if self.is_finished():
                raise ValueError("对局已结束")
            if self._archive_view_key:
                self._fork_in_place_unlocked(source_ply=len(self.move_records) + 1)
            persona = self.catalog.get(self.character)
            rel = self.bridge.get_relationship_snapshot(self.character)
            w_pct = float(self.latest_eval.get("white_win_pct", 50.0))
            ai_win_pct = (100.0 - w_pct) if self.user_color == chess.WHITE else w_pct

            # Decision thresholds depend on AI win%, aggression, ply count, and affection!
            threshold = 53.0 + persona.aggression * 12.0 - (rel.get("affection", 50) - 50) * 0.12
            accepted = len(self.move_records) >= 10 and ai_win_pct <= threshold
            self._revision += 1

            if accepted:
                self.custom_result = {
                    "over": True,
                    "winner": "draw",
                    "result": "1/2-1/2",
                    "reason": "agreement",
                    "reason_zh": "协议和棋",
                }
                self.pending_commentary = {
                    "type": "draw_accept",
                    "event_key": "draw",
                    "prompt": "用户向你提议和棋，考虑到当前局势，你接受了和棋提议。请用你的性格回应一句。",
                }
                self._archive_match_unlocked()
            else:
                self.pending_commentary = {
                    "type": "draw_decline",
                    "event_key": "draw_decline",
                    "prompt": f"用户向你提议和棋，但你拒绝了（当前已走 {len(self.move_records)} 手，你的胜率约 {ai_win_pct:.0f}%）。请用你的性格干脆或俏皮地拒绝求和，鼓励继续下完！",
                }
            self._save_snapshot_unlocked()
            state = self.serialize_state()
            state["draw_accepted"] = accepted
            return state

    def import_pgn_or_fen(self, text: str) -> dict[str, Any]:
        raw = str(text or "").strip()
        if not raw:
            raise ValueError("请输入有效的 PGN 或 FEN")

        with self._lock:
            # Check if it's a single-line FEN
            if "\n" not in raw and raw.count("/") == 7:
                return self.new_game(
                    character=self.character,
                    costume=self.costume,
                    user_color="white" if self.user_color == chess.WHITE else "black",
                    custom_elo=self.custom_elo,
                    time_control=self.time_control,
                    commentary_mode=self.commentary_mode,
                    start_fen=raw,
                    generate_greeting=False,
                )

            game = chess.pgn.read_game(io.StringIO(raw))
            if game is None:
                raise ValueError("无法解析该 PGN 棋谱")

            init_board = game.board()
            start_fen = init_board.fen()
            ucis: list[str] = []
            for move in game.mainline_moves():
                ucis.append(move.uci())

            review = self.engine.review_full_game(ucis, start_fen=start_fen, time_per_pos=None, depth=IMPORT_REVIEW_DEPTH)
            self._revision += 1
            self._match_key = uuid.uuid4().hex[:12]
            self._match_started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self._forked_from = ""
            self._source_ply = 0
            self._archive_view_key = ""
            self.clocks = None
            self.start_fen = start_fen
            self.board = chess.Board(start_fen)
            for uci in ucis:
                self.board.push(chess.Move.from_uci(uci))
            self.move_records = list(review["timeline"])
            self._moods.clear()
            self.custom_result = None
            self.drill_target = None
            self.opening_coach = False
            self._last_opening_tip = ""
            self.last_review = review
            # An imported game is a new game: the old conversation belonged to the
            # previous board and must not leak into this one. Keep it consistent with
            # new_game(), which resets both chat_history and pending_commentary.
            self.chat_history = []
            self._live_lines_cache = {}
            self.pending_commentary = None
            self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.05, depth=10)
            self._cache_live_lines_unlocked(self.board.fen(), self.latest_eval.get("lines"))
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def get_review_progress(self) -> dict[str, Any]:
        with self._lock:
            p = self._review_progress
            if not p.get("active") or p.get("revision") != self._revision:
                return {"active": False, "done": 0, "total": 0}
            return {"active": True, "done": int(p.get("done", 0)), "total": int(p.get("total", 0))}

    def run_game_review(self) -> dict[str, Any]:
        with self._lock:
            ucis = [m["uci"] for m in self.move_records]
            start_fen = self.start_fen
            character = self.character
            revision = self._revision
            cache = self._review_cache
            self._review_progress = {
                "active": True,
                "done": 0,
                "total": len(ucis) + 1,
                "revision": revision,
            }

        def _on_progress(done: int, total: int) -> None:
            with self._lock:
                if self._review_progress.get("revision") == revision:
                    self._review_progress["done"] = done
                    self._review_progress["total"] = total

        try:
            review = self.engine.review_full_game(
                ucis,
                start_fen=start_fen,
                time_per_pos=None,
                depth=REVIEW_DEPTH,
                existing_cache=cache,
                on_progress=_on_progress,
                should_cancel=lambda: self._revision != revision,
            )
        finally:
            with self._lock:
                if self._review_progress.get("revision") == revision:
                    self._review_progress = {"active": False, "done": 0, "total": 0, "revision": -1}

        with self._lock:
            if revision != self._revision:
                raise ValueError("棋局已变化，已取消旧复盘")
            self.move_records = list(review["timeline"])
            self.last_review = review
            self._archive_match_unlocked()
            self._save_snapshot_unlocked()
            user_side = "white" if self.user_color == chess.WHITE else "black"
            ai_side = "black" if user_side == "white" else "white"
            u_stats = review[user_side]
            a_stats = review[ai_side]
            board_ctx = self.build_llm_board_context()
            history_copy = list(self.chat_history)

        c = u_stats["counts"]
        total_plies = review.get("total_plies", len(self.move_records))
        summary_prompt = (
            f"整局国际象棋的赛后深度复盘报告出炉了！\n"
            f"- 本局总手数：{total_plies} 个半回合（{max(1, (total_plies + 1) // 2)} 回合）\n"
            f"- 用户的本局准确度：{u_stats['accuracy']}%（表现分约 {u_stats['estimated_elo']} Elo）\n"
            f"- 用户的着法统计：妙手 {c['brilliant']} 步、佳着 {c['great']} 步、最佳 {c['best']} 步、好棋/优秀 {c['good'] + c['excellent']} 步、"
            f"不精确 {c['inaccuracy']} 步、失误 {c['mistake']} 步、错失良机 {c['miss']} 步、大漏着 {c['blunder']} 步。\n"
            f"- 你的本局准确度：{a_stats['accuracy']}%\n"
            "请以你的角色身份，为他做一段温暖或傲娇或专业个性的赛后总结点评（2～4句话）！\n\n"
            "【数据来源硬约束】以上数字是**本局刚刚生成**的唯一有效数据。"
            "历史对话里出现的任何准确度、Elo、手数或评级数字都属于之前的对局，已经作废。"
            "如果你要引用具体数字，只能引用上面这几行；拿不准就只做定性评价（好/稳/冒进/可惜），不要编造或沿用旧数字。"
        )
        reply = self.bridge.generate_chess_dialogue(
            character=character,
            board_context=board_ctx,
            chat_history=history_copy,
            trigger_prompt=summary_prompt,
            fallback_event_key="good_user",
        )
        coach_msg = self._append_assistant_message(reply, board_ctx, badge="📊 赛后复盘点评")
        review["coach_comment"] = coach_msg
        review["user_side"] = user_side
        review["ai_side"] = ai_side
        return review

    def _append_assistant_message(self, reply: dict[str, Any], board_ctx: dict[str, Any], badge: str = "") -> dict[str, Any]:
        with self._lock:
            if reply["character"] != self.character or board_ctx["revision"] != self._revision:
                raise ValueError("棋局已变化，已取消旧台词")
            self.bridge.relationships.record(*reply["interaction"])
            item = {
                "id": len(self.chat_history) + 1,
                "role": "assistant",
                "character": reply["character"],
                "sender": reply["display_name"],
                "text": reply["text"],
                # What the voice should actually say (Japanese when that language is selected).
                "speech": reply.get("speech") or "",
                "speech_language": reply.get("speech_language") or "Chinese",
                "raw_content": reply["raw_content"],
                "lead_action": reply.get("lead_action", ""),
                "action": reply["action"],
                "badge": badge,
                "used_llm": reply["used_llm"],
                "truncated": bool(reply.get("truncated")),
                "time": datetime.now().strftime("%H:%M"),
            }
            self.chat_history.append(item)
            self._save_snapshot_unlocked()
            return item

    def _accept_clocks_unlocked(self, clocks: dict[str, Any] | None) -> None:
        if not isinstance(clocks, dict):
            return
        try:
            w = float(clocks["white"])
            b = float(clocks["black"])
        except (KeyError, TypeError, ValueError):
            return
        if 0 <= w <= 86400 and 0 <= b <= 86400:
            self.clocks = {"white": round(w, 1), "black": round(b, 1)}

    def _extract_user_mistakes_unlocked(self) -> tuple[float | None, list[dict[str, Any]]]:
        user_side = "white" if self.user_color == chess.WHITE else "black"
        user_moves = [m for m in self.move_records if m.get("mover") == user_side]
        accuracy = None
        if self.last_review and user_side in self.last_review:
            accuracy = float(self.last_review[user_side].get("accuracy", 0.0))
        elif user_moves:
            accuracy = round(sum(float(m.get("accuracy", 100.0)) for m in user_moves) / len(user_moves), 1)

        candidates = []
        for m in user_moves:
            if m.get("classification") not in ("blunder", "miss", "mistake"):
                continue
            best_san = m.get("best_move_san") or ""
            if not best_san or best_san == m.get("san"):
                continue
            candidates.append({
                "ply": int(m["ply"]),
                "san": str(m["san"]),
                "best_move_san": str(best_san),
                "best_move_uci": str(m.get("best_move_uci") or ""),
                "classification": str(m["classification"]),
                "badge": str(m.get("badge") or "?"),
                "label_zh": str(m.get("label_zh") or "失误"),
                "color": str(m.get("color") or "#e58f2a"),
                "fen_before": str(m["fen_before"]),
                "win_loss": float(m.get("win_loss") or 0.0),
                "accuracy": float(m.get("accuracy") or 0.0),
            })
        if len(candidates) > 8:
            candidates.sort(key=lambda x: x["win_loss"], reverse=True)
            candidates = sorted(candidates[:8], key=lambda x: x["ply"])
        return accuracy, candidates

    def _evaluate_drill_attempt_unlocked(
        self,
        user_cls: dict[str, Any],
        ai_rec: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        target = self.drill_target
        if not target:
            return None
        u_san = str(user_cls.get("san") or "")
        u_uci = str(user_cls.get("uci") or "")
        orig_san = str(target.get("original_san") or "")
        best_san = str(target.get("best_move_san") or "")
        best_uci = str(target.get("best_move_uci") or "")
        cls_key = str(user_cls.get("classification") or "")
        win_loss = float(user_cls.get("win_loss") or 0.0)

        matched_best = bool((best_san and u_san == best_san) or (best_uci and u_uci == best_uci))
        strong_alt = (
            u_san != orig_san
            and cls_key in ("brilliant", "great", "best", "excellent")
            and win_loss <= 3.0
        )
        solved = matched_best or strong_alt
        self.drill_target = {
            **target,
            "status": "solved" if solved else "missed",
            "played_san": u_san,
        }
        if solved:
            self.bridge.relationships.mark_mistake_solved(
                str(target.get("match_key") or ""),
                int(target.get("ply") or 0),
                u_san,
            )
        if self.commentary_mode == "quiet":
            return None
        ai_note = f"你随后应对了 `{ai_rec['san']}`。" if ai_rec else ""
        if solved:
            return {
                "type": "drill_solved",
                "event_key": "drill_solved",
                "prompt": (
                    f"错题重练闯关成功！上次用户在这个局面走了失误 `{orig_san}`，"
                    f"这次他找出了强手 `{u_san}`（引擎推荐 `{best_san}`）！{ai_note}"
                    "请用你的角色性格开心地夸奖他攻克了这道错题，并鼓励他顺势把这盘残局下完（1～2句话）！"
                ),
            }
        return {
            "type": "drill_retry",
            "event_key": "drill_retry",
            "prompt": (
                f"正在进行错题重练：上次用户在这里走了 `{orig_san}`，这次他尝试了 `{u_san}`（评级【{user_cls.get('label_zh', '不够精确')}】），"
                f"还没有找到真正的最佳反击/防守（不要直接剧透最佳着法 `{best_san}`）。"
                "请用你的性格温柔或傲娇地提醒他这一步仍有破绽，建议他可以点「悔棋一步」再试一次（1～2句话）！"
            ),
        }

    def _archive_match_unlocked(self, *, allow_unfinished: bool = False,
                                reason_zh_override: str = "") -> None:
        if self.drill_target is not None:
            return
        if len(self.move_records) < (1 if allow_unfinished else 2):
            return
        persona = self.catalog.get(self.character)
        ucis = [m["uci"] for m in self.move_records]
        opening = OPENING_BOOK.identify_game(ucis, start_fen=self.start_fen)
        outcome = self.game_outcome_dict()
        accuracy, mistakes = self._extract_user_mistakes_unlocked()
        if not outcome["over"] and not allow_unfinished and not mistakes:
            return
        self.bridge.relationships.save_match({
            "match_key": self._match_key,
            "played_at": self._match_started_at,
            "character": self.character,
            "display_name": persona.display_name,
            "user_color": "white" if self.user_color == chess.WHITE else "black",
            "elo": self.custom_elo or persona.elo,
            "opening_name": f"{opening['eco']} {opening['name_zh']}",
            "result": outcome["result"] if outcome["over"] else "*",
            "winner": outcome["winner"] if outcome["over"] else "",
            "reason_zh": reason_zh_override or outcome["reason_zh"],
            "plies": len(self.move_records),
            "accuracy": accuracy,
            "start_fen": self.start_fen,
            "pgn": self.export_pgn(),
            "mistakes": mistakes,
            "moves": self.move_records,
            "forked_from": self._forked_from,
            "source_ply": self._source_ply,
            "time_control": self.time_control,
            "custom_elo": self.custom_elo,
            "costume": self.costume,
        })

    def _fork_in_place_unlocked(self, *, source_ply: int) -> None:
        """Promote an archive review into a new live branch under a fresh key."""
        parent = self._archive_view_key
        if not parent:
            return
        self._forked_from = parent
        self._source_ply = max(1, int(source_ply or 1))
        self._archive_view_key = ""
        self._match_key = uuid.uuid4().hex[:12]
        self._match_started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.last_review = None
        self._revision += 1

    def park_current_unfinished(self) -> bool:
        """Store the in-progress live game in history as an unfinished match."""
        with self._lock:
            if self._archive_view_key or self.drill_target is not None:
                return False
            if not self.move_records or self.is_finished():
                return False
            self._archive_match_unlocked(allow_unfinished=True, reason_zh_override="中途保存")
            self._save_snapshot_unlocked()
            return True

    def get_archive_detail(self, match_key: str) -> dict[str, Any]:
        """Read-only history detail: never mutates the active session."""
        match = self.bridge.relationships.get_match(str(match_key or ""))
        if not match:
            raise ValueError("未找到该历史对局记录")
        start_fen = str(match.get("start_fen") or chess.STARTING_FEN)
        pgn = str(match.get("pgn") or "")
        san_moves: list[str] = []
        uci_moves: list[str] = []
        fens: list[str] = [start_fen]
        rich_moves: list[dict[str, Any]] = []

        stored = [m for m in (match.get("moves") or []) if isinstance(m, dict) and m.get("uci")]
        stored.sort(key=lambda m: int(m.get("ply") or 0))
        complete = (
            bool(stored)
            and [int(m.get("ply") or 0) for m in stored] == list(range(1, len(stored) + 1))
            and int(match.get("plies") or len(stored)) == len(stored)
        )
        board = chess.Board(start_fen)
        if complete:
            for rec in stored:
                try:
                    move = chess.Move.from_uci(str(rec["uci"]))
                    if move not in board.legal_moves:
                        break
                except ValueError:
                    break
                uci_moves.append(move.uci())
                san_moves.append(str(rec.get("san") or board.san(move)))
                board.push(move)
                fens.append(board.fen())
                rich_moves.append({
                    key: rec.get(key) for key in (
                        "ply", "san", "uci", "mover", "classification", "label_zh",
                        "badge", "accuracy", "eval_text", "white_win_pct",
                        "best_move_san", "color", "gives_check", "is_capture",
                    )
                })
        if not uci_moves and pgn:
            game = chess.pgn.read_game(io.StringIO(pgn))
            if game is not None:
                board = game.board()
                start_fen = board.fen()
                fens = [start_fen]
                for move in game.mainline_moves():
                    san_moves.append(board.san(move))
                    uci_moves.append(move.uci())
                    board.push(move)
                    fens.append(board.fen())
                rich_moves = []
        if complete and len(uci_moves) != len(stored):
            # A truncated/invalid stored timeline: fall back to the PGN.
            uci_moves, san_moves, fens, rich_moves = [], [], [start_fen], []
            if pgn:
                game = chess.pgn.read_game(io.StringIO(pgn))
                if game is not None:
                    board = game.board()
                    fens = [board.fen()]
                    for move in game.mainline_moves():
                        san_moves.append(board.san(move))
                        uci_moves.append(move.uci())
                        board.push(move)
                        fens.append(board.fen())

        terminal = [chess.Board(start_fen).is_game_over()] if not uci_moves else []
        check_board = chess.Board(start_fen)
        if not terminal:
            terminal.append(check_board.is_game_over())
        for uci in uci_moves:
            try:
                move = chess.Move.from_uci(uci)
                if move not in check_board.legal_moves:
                    break
            except ValueError:
                break
            check_board.push(move)
            terminal.append(check_board.is_game_over())
        if len(terminal) != len(san_moves) + 1:
            terminal = []

        meta = {
            key: value for key, value in match.items()
            if key not in ("moves", "pgn")
        }
        meta["pgn"] = pgn
        meta["mistakes"] = list(match.get("mistakes") or [])
        return {
            "match": meta,
            "moves": rich_moves if len(rich_moves) == len(san_moves) else [],
            "san_moves": san_moves,
            "uci_moves": uci_moves,
            "fens": fens if len(fens) == len(san_moves) + 1 else [start_fen],
            "terminal": terminal,
            "start_fen": start_fen,
            "is_unfinished": str(match.get("result") or "*") == "*",
            "pgn": pgn,
        }

    def fork_archived_match(self, match_key: str, ply: int) -> dict[str, Any]:
        """Start a new branch from before `ply` (1-based) of an archived match."""
        with self._lock:
            match = self.bridge.relationships.get_match(str(match_key or ""))
            if not match:
                raise ValueError("未找到该历史对局记录")
            try:
                ply = int(ply)
            except (TypeError, ValueError):
                raise ValueError("无效的分支手数") from None
            pgn = str(match.get("pgn") or "")
            start_fen = str(match.get("start_fen") or chess.STARTING_FEN)
            stored = [m for m in (match.get("moves") or []) if isinstance(m, dict) and m.get("uci")]
            stored.sort(key=lambda m: int(m.get("ply") or 0))
            complete = (
                bool(stored)
                and [int(m.get("ply") or 0) for m in stored] == list(range(1, len(stored) + 1))
                and int(match.get("plies") or len(stored)) == len(stored)
            )
            prefix_records: list[dict[str, Any]] = []
            if complete:
                total = len(stored)
                if ply < 1 or ply > total + 1:
                    raise ValueError("无效的分支手数")
                prefix_records = [dict(m) for m in stored[: ply - 1]]
                board = chess.Board(start_fen)
                for rec in prefix_records:
                    move = chess.Move.from_uci(str(rec["uci"]))
                    if move not in board.legal_moves:
                        raise ValueError("历史棋谱已损坏，无法创建分支")
                    board.push(move)
            else:
                game = chess.pgn.read_game(io.StringIO(pgn)) if pgn else None
                if game is None:
                    raise ValueError("历史棋谱已损坏，无法创建分支")
                start_fen = game.board().fen()
                game_moves = list(game.mainline_moves())
                total = len(game_moves)
                if ply < 1 or ply > total + 1:
                    raise ValueError("无效的分支手数")
                prefix_moves = game_moves[: ply - 1]
                board = game.board()
                for move in prefix_moves:
                    board.push(move)
                if prefix_moves:
                    review = self.engine.review_full_game(
                        [m.uci() for m in prefix_moves],
                        start_fen=start_fen, time_per_pos=None, depth=IMPORT_REVIEW_DEPTH,
                    )
                    prefix_records = list(review["timeline"])
                else:
                    prefix_records = []
            if board.is_game_over():
                raise ValueError("该局面已经终局，无法继续对弈；请选择更早的一手")

            try:
                persona = self.catalog.get(str(match.get("character") or ""))
            except ValueError:
                persona = self.catalog.get(self.catalog.default)
            choices = self.catalog.costumes(persona.character)
            costume = str(match.get("costume") or "")
            if costume not in choices:
                costume = next(iter(choices), "")
            raw_custom_elo = match.get("custom_elo")
            try:
                custom_elo = (
                    int(raw_custom_elo)
                    if raw_custom_elo is not None and int(raw_custom_elo) >= 400
                    else None
                )
            except (TypeError, ValueError):
                custom_elo = None
            time_control = str(match.get("time_control") or "rapid_10_0") or "rapid_10_0"
            if time_control not in (
                "rapid_10_0", "rapid_15_10", "blitz_5_0", "blitz_3_2",
                "bullet_1_0", "unlimited",
            ):
                time_control = "rapid_10_0"

            self.character = persona.character
            self.costume = costume
            self.costume_name = choices.get(costume, "")
            self.random_costume = False
            self.user_color = chess.BLACK if match.get("user_color") == "black" else chess.WHITE
            self.custom_elo = custom_elo
            self.time_control = time_control
            self.opening_coach = False
            self._last_opening_tip = ""
            self.start_fen = start_fen
            self.board = board
            self.move_records = prefix_records
            self._moods = {}
            self._revision += 1
            self._match_key = uuid.uuid4().hex[:12]
            self._match_started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self._forked_from = str(match["match_key"])
            self._source_ply = ply
            self._archive_view_key = ""
            self.clocks = None
            self.chat_history = []
            self._review_cache = {}
            self._live_lines_cache = {}
            self.custom_result = None
            self.drill_target = None
            self.last_review = None
            self.pending_commentary = None
            self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.05, depth=10)
            self._cache_live_lines_unlocked(self.board.fen(), self.latest_eval.get("lines"))
            if not self.board.is_game_over() and self.board.turn != self.user_color:
                _, pos2_lines = self._play_ai_turn_unlocked()
                if pos2_lines and not self.is_finished():
                    self.latest_eval = lines_to_eval_dict(self.board, pos2_lines)
            if self.commentary_mode != "quiet":
                self.pending_commentary = {
                    "type": "fork",
                    "event_key": "fork",
                    "prompt": (
                        f"用户翻出了之前与{persona.display_name}的一局棋（{match.get('played_at') or '此前'}），"
                        f"从第 {ply} 手之前的局面开了一个新分支继续对弈。"
                        "请用你的角色性格自然地说一句『从这里接着下吧』之类的开场话（1～2句话），并结合当前局面。"
                    ),
                }
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def drill_mistake(self, match_key: str, ply: int) -> dict[str, Any]:
        match = self.bridge.relationships.get_match(match_key)
        if not match:
            raise ValueError("未找到该历史对局记录")
        target = next((m for m in match.get("mistakes") or [] if int(m.get("ply", -1)) == int(ply)), None)
        if not target or not target.get("fen_before"):
            raise ValueError("未找到对应的错题局面")
        char_id = match["character"]
        try:
            self.catalog.get(char_id)
        except ValueError:
            char_id = self.catalog.default
        with self._lock:
            self.new_game(
                character=char_id,
                user_color=match.get("user_color") or "white",
                custom_elo=match.get("elo"),
                time_control=self.time_control,
                commentary_mode=self.commentary_mode,
                start_fen=target["fen_before"],
                generate_greeting=False,
            )
            self.drill_target = {
                "match_key": str(match["match_key"]),
                "ply": int(target["ply"]),
                "original_san": str(target["san"]),
                "best_move_san": str(target["best_move_san"]),
                "best_move_uci": str(target.get("best_move_uci") or ""),
                "label_zh": str(target.get("label_zh") or "失误"),
                "status": "active",
                "played_san": "",
            }
            self.pending_commentary = {
                "type": "drill",
                "event_key": "hint",
                "prompt": (
                    f"用户从错题本载入了之前第 {target['ply']} 手的失误局面重练（上次在这里走了 `{target['san']}` 被判为【{target['label_zh']}】）。"
                    f"请不要直接说出最佳着法 `{target['best_move_san']}`，而是用你的性格温柔或俏皮地鼓励他仔细观察当前盘面、找出更好的走法（1～2句话）！"
                ),
            }
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def drill_next_mistake(self, *, exclude_match_key: str = "", exclude_ply: int = -1) -> dict[str, Any]:
        with self._lock:
            cur = self.drill_target or {}
            ex_key = str(exclude_match_key or cur.get("match_key") or "")
            ex_ply = int(exclude_ply if exclude_ply >= 0 else cur.get("ply", -1))
            nxt, remaining = self.bridge.relationships.next_unsolved_mistake(
                exclude_match_key=ex_key, exclude_ply=ex_ply
            )
            if nxt is None:
                return {"done": True, "remaining_unsolved": 0, "state": self.serialize_state()}
            state = self.drill_mistake(str(nxt["match_key"]), int(nxt["ply"]))
            return {"done": False, "remaining_unsolved": remaining, "state": state}

    def load_archived_match(self, match_key: str) -> dict[str, Any]:
        match = self.bridge.relationships.get_match(match_key)
        if not match or not match.get("pgn"):
            raise ValueError("未找到可载入的历史棋谱")
        with self._lock:
            try:
                persona = self.catalog.get(match["character"])
                self.character = persona.character
                choices = self.catalog.costumes(persona.character)
                saved_costume = str(match.get("costume") or "")
                if saved_costume and saved_costume in choices:
                    self.costume = saved_costume
                    self.costume_name = choices.get(saved_costume, "")
                if self.costume not in choices:
                    self.costume = next(iter(choices), "")
                    self.costume_name = choices.get(self.costume, "")
            except ValueError:
                pass
            self.user_color = chess.BLACK if match.get("user_color") == "black" else chess.WHITE
            self.import_pgn_or_fen(match["pgn"])
            self._match_key = str(match["match_key"])
            self._match_started_at = str(match.get("played_at") or self._match_started_at)
            self._forked_from = str(match.get("forked_from") or "")
            self._source_ply = int(match.get("source_ply") or 0)
            # Review-only mirror of the archived game; a move/retry forks a branch.
            self._archive_view_key = str(match["match_key"])
            self._save_snapshot_unlocked()
            return self.serialize_state()

    def _save_snapshot_unlocked(self) -> None:
        if not self.snapshot_path:
            return
        payload = {
            "version": 1,
            "match_key": self._match_key,
            "match_started_at": self._match_started_at,
            "character": self.character,
            "costume": self.costume,
            "costume_name": self.costume_name,
            "random_costume": self.random_costume,
            "user_color": "white" if self.user_color == chess.WHITE else "black",
            "custom_elo": self.custom_elo,
            "time_control": self.time_control,
            "commentary_mode": self.commentary_mode,
            "opening_coach": self.opening_coach,
            "start_fen": self.start_fen,
            "move_records": self.move_records,
            "moods": {str(k): asdict(v) for k, v in self._moods.items()},
            "chat_history": self.chat_history[-60:],
            "latest_eval": {
                "white_cp": self.latest_eval.get("white_cp", 0),
                "white_mate": self.latest_eval.get("white_mate"),
                "eval_text": self.latest_eval.get("eval_text", "0.00"),
                "white_win_pct": self.latest_eval.get("white_win_pct", 50.0),
                "best_move_uci": self.latest_eval.get("best_move_uci", ""),
                "best_move_san": self.latest_eval.get("best_move_san", ""),
                "pv_san": self.latest_eval.get("pv_san") or [],
            },
            "custom_result": self.custom_result,
            "drill_target": self.drill_target,
            "forked_from": self._forked_from,
            "source_ply": self._source_ply,
            "archive_view": self._archive_view_key,
            "last_review": self.last_review,
            "clocks": self.clocks,
        }
        try:
            self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.snapshot_path.with_suffix(".tmp")
            # Flush before the atomic replace so a crash cannot leave a truncated
            # resume snapshot. Same durable-write pattern as ConfigManager.save().
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            tmp.replace(self.snapshot_path)
        except OSError:
            pass

    def _load_snapshot_unlocked(self) -> bool:
        if not self.snapshot_path or not self.snapshot_path.is_file():
            return False
        try:
            data = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                return False
            char_id = str(data.get("character") or self.catalog.default)
            try:
                persona = self.catalog.get(char_id)
            except ValueError:
                persona = self.catalog.get(self.catalog.default)
            choices = self.catalog.costumes(persona.character)
            costume = str(data.get("costume") or "")
            if costume not in choices:
                costume = next(iter(choices), "")
            start_fen = str(data.get("start_fen") or chess.STARTING_FEN)
            board = chess.Board(start_fen)
            records = list(data.get("move_records") or [])
            for rec in records:
                mv = chess.Move.from_uci(str(rec["uci"]))
                if mv not in board.legal_moves:
                    return False
                board.push(mv)
            self._match_key = str(data.get("match_key") or uuid.uuid4().hex[:12])
            self._match_started_at = str(data.get("match_started_at") or datetime.now().strftime("%Y-%m-%d %H:%M"))
            self.character = persona.character
            self.costume = costume
            self.costume_name = choices.get(costume, "")
            self.random_costume = bool(data.get("random_costume"))
            self.user_color = chess.BLACK if data.get("user_color") == "black" else chess.WHITE
            raw_elo = data.get("custom_elo")
            self.custom_elo = int(raw_elo) if raw_elo and int(raw_elo) >= 400 else None
            self.time_control = str(data.get("time_control") or "rapid_10_0")
            cm = str(data.get("commentary_mode") or "smart")
            self.commentary_mode = cm if cm in ("smart", "every_turn", "quiet") else "smart"
            self.opening_coach = bool(data.get("opening_coach"))
            self._last_opening_tip = ""
            self.start_fen = start_fen
            self.board = board
            self.move_records = records
            self._moods = {
                int(k): TableMood(**v)
                for k, v in (data.get("moods") or {}).items()
                if isinstance(v, dict)
            }
            self.chat_history = list(data.get("chat_history") or [])
            if isinstance(data.get("latest_eval"), dict):
                self.latest_eval = data["latest_eval"]
            else:
                self.latest_eval = self.engine.evaluate_position(self.board, time_limit=0.04, depth=9)
            self.custom_result = data.get("custom_result") if isinstance(data.get("custom_result"), dict) else None
            self.drill_target = data.get("drill_target") if isinstance(data.get("drill_target"), dict) else None
            self._forked_from = str(data.get("forked_from") or "")
            self._source_ply = int(data.get("source_ply") or 0)
            self._archive_view_key = str(data.get("archive_view") or "")
            self.last_review = data.get("last_review") if isinstance(data.get("last_review"), dict) else None
            self.clocks = None
            self._accept_clocks_unlocked(data.get("clocks"))
            self.pending_commentary = None
            self._revision += 1
            return True
        except Exception:
            return False

    def is_finished(self) -> bool:
        return bool(self.custom_result) or self.board.is_game_over()

    def game_outcome_dict(self) -> dict[str, Any]:
        if self.custom_result:
            return dict(self.custom_result)
        if not self.board.is_game_over():
            return {"over": False, "winner": "", "result": "*", "reason": "", "reason_zh": "进行中"}
        outcome = self.board.outcome()
        if outcome is None:
            return {"over": True, "winner": "draw", "result": "1/2-1/2", "reason": "draw", "reason_zh": "和棋"}
        reason_map = {
            chess.Termination.CHECKMATE: ("checkmate", "将死"),
            chess.Termination.STALEMATE: ("stalemate", "逼和（无子可动）"),
            chess.Termination.INSUFFICIENT_MATERIAL: ("insufficient_material", "子力不足和棋"),
            chess.Termination.SEVENTYFIVE_MOVES: ("75_moves", "75回合规则和棋"),
            chess.Termination.FIVEFOLD_REPETITION: ("repetition", "重复局面和棋"),
            chess.Termination.FIFTY_MOVES: ("50_moves", "50回合规则和棋"),
            chess.Termination.THREEFOLD_REPETITION: ("repetition", "三次重复局面和棋"),
        }
        r_en, r_zh = reason_map.get(outcome.termination, ("game_over", "终局"))
        if outcome.winner == chess.WHITE:
            return {"over": True, "winner": "white", "result": "1-0", "reason": r_en, "reason_zh": r_zh}
        if outcome.winner == chess.BLACK:
            return {"over": True, "winner": "black", "result": "0-1", "reason": r_en, "reason_zh": r_zh}
        return {"over": True, "winner": "draw", "result": "1/2-1/2", "reason": r_en, "reason_zh": r_zh}

    def export_pgn(self) -> str:
        persona = self.catalog.get(self.character)
        game = chess.pgn.Game()
        game.headers["Event"] = "Bandori Chess Arena"
        game.headers["Site"] = "Bandori Chess"
        game.headers["Date"] = datetime.now().strftime("%Y.%m.%d")
        if self.user_color == chess.WHITE:
            game.headers["White"] = "Player"
            game.headers["Black"] = f"{persona.display_name} ({self.custom_elo or persona.elo})"
        else:
            game.headers["White"] = f"{persona.display_name} ({self.custom_elo or persona.elo})"
            game.headers["Black"] = "Player"
        outcome = self.game_outcome_dict()
        game.headers["Result"] = outcome["result"]
        if self.start_fen != chess.STARTING_FEN:
            game.setup(chess.Board(self.start_fen))
        node = game
        for rec in self.move_records:
            m = chess.Move.from_uci(rec["uci"])
            node = node.add_variation(m)
            if rec.get("badge"):
                node.comment = f"[{rec['label_zh']} {rec['badge']}] eval={rec['eval_text']}"
        exporter = chess.pgn.StringExporter(headers=True, variations=False, comments=True)
        return game.accept(exporter)

    def build_llm_board_context(self) -> dict[str, Any]:
        persona = self.catalog.get(self.character)
        ucis = [m["uci"] for m in self.move_records]
        opening = OPENING_BOOK.identify_game(ucis, start_fen=self.start_fen)
        mat = compute_captured_and_material(self.board)
        net_w = mat["net_white"]
        if net_w > 0:
            mat_sum = f"白方多 {net_w} 分子力"
        elif net_w < 0:
            mat_sum = f"黑方多 {abs(net_w)} 分子力"
        else:
            mat_sum = "双方子力均等"

        w_win = float(self.latest_eval.get("white_win_pct", 50.0))
        ai_is_white = self.user_color == chess.BLACK
        ai_win = w_win if ai_is_white else (100.0 - w_win)
        if ai_win >= 70:
            adv_sum = f"你（{persona.display_name}）处于明显优势"
        elif ai_win >= 57:
            adv_sum = f"你（{persona.display_name}）略占上风"
        elif ai_win <= 30:
            adv_sum = "用户处于明显优势，你正面临压力"
        elif ai_win <= 43:
            adv_sum = "用户略占主动"
        else:
            adv_sum = "双方局势难解难分"

        # Format short SAN list
        san_pairs: list[str] = []
        for i in range(0, len(self.move_records), 2):
            w_m = self.move_records[i]["san"]
            b_m = self.move_records[i + 1]["san"] if i + 1 < len(self.move_records) else ""
            san_pairs.append(f"{i//2 + 1}. {w_m} {b_m}".strip())
        short_pgn = " ".join(san_pairs[-10:]) if san_pairs else "（尚未落子）"

        user_side = "white" if self.user_color == chess.WHITE else "black"
        last_user = next((m for m in reversed(self.move_records) if m["mover"] == user_side), None)
        last_ai = next((m for m in reversed(self.move_records) if m["mover"] != user_side), None)

        mood = self._table_mood(self.game_outcome_dict())
        return {
            "revision": self._revision,
            "match_key": self._match_key,
            "opening_tip": self._last_opening_tip,
            "mood_prompt": mood.prompt(),
            "encourage": mood.event == "encourage" and mood.strength == 2,
            "effective_elo": self.custom_elo or persona.elo,
            "ai_color_zh": "白方" if ai_is_white else "黑方",
            "user_color_zh": "白方" if self.user_color == chess.WHITE else "黑方",
            "opening_eco": opening["eco"],
            "opening_name": opening["name_zh"],
            "fen": self.board.fen(),
            "pgn_moves_short": short_pgn,
            "material_summary": mat_sum,
            "eval_text": self.latest_eval.get("eval_text", "0.00"),
            "ai_win_pct": round(ai_win, 1),
            "advantage_summary": adv_sum,
            "best_move_san": self.latest_eval.get("best_move_san", ""),
            "best_line_hint": " -> ".join(self.latest_eval.get("pv_san") or []) or "无",
            "last_user_move": last_user,
            "last_ai_move": last_ai,
        }

    def serialize_state(self) -> dict[str, Any]:
        with self._lock:
            persona = self.catalog.get(self.character)
            ucis = [m["uci"] for m in self.move_records]
            opening = OPENING_BOOK.identify_game(ucis, start_fen=self.start_fen)
            mat = compute_captured_and_material(self.board)
            outcome = self.game_outcome_dict()
            check_sq = ""
            if self.board.is_check():
                ksq = self.board.king(self.board.turn)
                if ksq is not None:
                    check_sq = chess.square_name(ksq)

            drill_public = None
            if self.drill_target is not None:
                _, rem_unsolved = self.bridge.relationships.next_unsolved_mistake()
                drill_public = {**self.drill_target, "remaining_unsolved": rem_unsolved}

            return {
                "match_key": self._match_key,
                "character": self.character,
                "costume": self.costume,
                "costume_name": self.costume_name,
                "random_costume": self.random_costume,
                "persona": persona.to_public_dict(),
                "effective_elo": self.custom_elo or persona.elo,
                "custom_elo": self.custom_elo,
                "user_color": "white" if self.user_color == chess.WHITE else "black",
                "ai_color": "black" if self.user_color == chess.WHITE else "white",
                "turn": "white" if self.board.turn == chess.WHITE else "black",
                "fen": self.board.fen(),
                "start_fen": self.start_fen,
                "check_square": check_sq,
                "time_control": self.time_control,
                "clocks": self.clocks,
                "commentary_mode": self.commentary_mode,
                "opening_coach": self.opening_coach,
                "opening": opening,
                "material": mat,
                "legal_moves": legal_moves_map(self.board) if not outcome["over"] else {},
                "moves": self.move_records,
                "eval": {
                    "white_cp": self.latest_eval.get("white_cp", 0),
                    "white_mate": self.latest_eval.get("white_mate"),
                    "eval_text": self.latest_eval.get("eval_text", "0.00"),
                    "white_win_pct": self.latest_eval.get("white_win_pct", 50.0),
                    "pv_san": self.latest_eval.get("pv_san") or [],
                },
                "outcome": outcome,
                "drill": drill_public,
                "forked_from": self._forked_from,
                "source_ply": self._source_ply,
                "archive_view": bool(self._archive_view_key),
                "table_mood": self._table_mood(outcome).public(),
                "has_pending_commentary": self.pending_commentary is not None,
                "chat_history": self.chat_history,
                "relationship": self.bridge.get_relationship_snapshot(self.character),
                "engine_name": self.engine.engine_name,
                "pgn": self.export_pgn(),
                "review": self.last_review,
                "classification_meta": CLASSIFICATION_META,
            }
