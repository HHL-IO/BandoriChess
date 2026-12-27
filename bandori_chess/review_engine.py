"""Stockfish UCI Engine Wrapper, Personality Move Selector & Chess.com-Grade Game Review Core."""
from __future__ import annotations

import math
import os
from pathlib import Path
import random
import threading
from typing import Any, Callable

import chess
import chess.engine

from bandori_chess.openings import OPENING_BOOK
from bandori_chess.personas import ChessPersona


PIECE_VALUES: dict[int, int] = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 0,
}

CLASSIFICATION_META: dict[str, dict[str, str]] = {
    "brilliant": {"badge": "!!", "label_zh": "妙手", "label_en": "Brilliant", "color": "#1baca6"},
    "great": {"badge": "!", "label_zh": "佳着", "label_en": "Great", "color": "#5c8bb0"},
    "best": {"badge": "★", "label_zh": "最佳", "label_en": "Best", "color": "#96bc4b"},
    "excellent": {"badge": "👍", "label_zh": "优秀", "label_en": "Excellent", "color": "#96bc4b"},
    "good": {"badge": "✓", "label_zh": "好棋", "label_en": "Good", "color": "#96af8b"},
    "book": {"badge": "📖", "label_zh": "理论棋", "label_en": "Book", "color": "#a88865"},
    "inaccuracy": {"badge": "?!", "label_zh": "不精确", "label_en": "Inaccuracy", "color": "#f7c631"},
    "mistake": {"badge": "?", "label_zh": "失误", "label_en": "Mistake", "color": "#e58f2a"},
    "miss": {"badge": "✖", "label_zh": "错失良机", "label_en": "Miss", "color": "#ff6b6b"},
    "blunder": {"badge": "??", "label_zh": "大漏着", "label_en": "Blunder", "color": "#ca3431"},
}

ALL_CLASSES = tuple(CLASSIFICATION_META.keys())
CENTER_SQUARES = (chess.D4, chess.E4, chess.D5, chess.E5)
EXTENDED_CENTER = (
    chess.C3, chess.D3, chess.E3, chess.F3,
    chess.C4, chess.D4, chess.E4, chess.F4,
    chess.C5, chess.D5, chess.E5, chess.F5,
    chess.C6, chess.D6, chess.E6, chess.F6,
)


def score_to_cp_and_mate(score: chess.engine.PovScore, perspective: chess.Color) -> tuple[int, int | None]:
    pov = score.pov(perspective)
    mate = pov.mate()
    if mate is not None:
        if mate > 0:
            cp = 10000 - min(abs(mate), 50) * 50
        elif mate < 0:
            cp = -10000 + min(abs(mate), 50) * 50
        else:
            cp = 0
        return cp, mate
    cp = pov.score(mate_score=10000)
    return int(cp if cp is not None else 0), None


def cp_to_win_pct(cp: int, mate: int | None = None) -> float:
    """Convert centipawns (from mover/side perspective) to expected win percentage [0..100]."""
    if mate is not None:
        if mate > 0:
            return max(99.2, 100.0 - 0.08 * min(mate, 10))
        if mate < 0:
            return min(0.8, 0.08 * min(abs(mate), 10))
    clamped = max(-1500, min(1500, int(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * clamped)) - 1.0)


def win_loss_to_accuracy(win_loss: float) -> float:
    loss = max(0.0, float(win_loss))
    raw = 103.1668 * math.exp(-0.04354 * loss) - 3.1669
    return max(0.0, min(100.0, raw))


def format_eval_text(white_cp: int, white_mate: int | None) -> str:
    if white_mate is not None:
        if white_mate > 0:
            return f"+M{white_mate}"
        if white_mate < 0:
            return f"-M{abs(white_mate)}"
        return "0.0"
    val = white_cp / 100.0
    return f"{val:+.2f}" if abs(val) < 10 else f"{val:+.1f}"


def material_balance_cp(board: chess.Board, color: chess.Color) -> int:
    total = 0
    for pt, val in PIECE_VALUES.items():
        if pt == chess.KING:
            continue
        total += len(board.pieces(pt, color)) * val
        total -= len(board.pieces(pt, not color)) * val
    return total


def detect_sacrifice(board_before: chess.Board, move: chess.Move) -> bool:
    """Return True if `move` sacrifices material or intentionally places/leaves a valuable
    piece en prise to a strictly lower-value attacker or undefended capture."""
    mover = board_before.turn
    opp = not mover
    moved_piece = board_before.piece_at(move.from_square)
    if moved_piece is None:
        return False
    captured_piece = board_before.piece_at(move.to_square)
    captured_val = PIECE_VALUES.get(captured_piece.piece_type, 0) if captured_piece else 0

    after = board_before.copy(stack=False)
    after.push(move)

    # Check if the moved piece itself landed on a square where opponent can win material
    moved_val = PIECE_VALUES.get(move.promotion or moved_piece.piece_type, 0)
    if moved_val >= 300:
        attackers = after.attackers(opp, move.to_square)
        if attackers:
            defenders = after.attackers(mover, move.to_square)
            min_attacker_val = min(
                PIECE_VALUES.get(after.piece_at(sq).piece_type, 9999)
                for sq in attackers
                if after.piece_at(sq)
            )
            # Leaving piece undefended or attacked by cheaper unit without equal immediate capture
            if not defenders and moved_val - captured_val >= 200:
                return True
            if min_attacker_val + 150 <= moved_val - captured_val:
                return True

    # Or leaving another friendly minor/major piece hanging to create an attack
    for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT):
        p_val = PIECE_VALUES[pt]
        for sq in after.pieces(pt, mover):
            if sq == move.to_square:
                continue
            attackers = after.attackers(opp, sq)
            if not attackers:
                continue
            defenders = after.attackers(mover, sq)
            min_att = min(
                PIECE_VALUES.get(after.piece_at(a).piece_type, 9999)
                for a in attackers
                if after.piece_at(a)
            )
            if (not defenders and p_val - captured_val >= 280) or (min_att + 180 <= p_val - captured_val):
                # Verify that piece was NOT already equally hanging before
                was_attacked = board_before.attackers(opp, sq)
                was_defended = board_before.attackers(mover, sq)
                if not was_attacked or was_defended:
                    return True
    return False


def discover_stockfish_binary(project_root: Path, override: str = "") -> Path | None:
    env_override = str(override or "").strip() or os.environ.get("BANDORI_CHESS_STOCKFISH", "").strip()
    if env_override and Path(env_override).is_file():
        return Path(env_override).resolve()
    vendor_dir = project_root / "vendor" / "stockfish"
    if vendor_dir.is_dir():
        for candidate in sorted(vendor_dir.rglob("stockfish*.exe" if os.name == "nt" else "stockfish*")):
            if candidate.is_file():
                return candidate.resolve()
    return None


class PurePythonFallbackEvaluator:
    """Lightweight alpha-beta fallback used ONLY if Stockfish binary is temporarily absent."""

    PST_PAWN = (
        0,  0,  0,  0,  0,  0,  0,  0,
        5, 10, 10,-20,-20, 10, 10,  5,
        5, -5,-10,  0,  0,-10, -5,  5,
        0,  0,  0, 25, 25,  0,  0,  0,
        5,  5, 10, 28, 28, 10,  5,  5,
       10, 10, 20, 32, 32, 20, 10, 10,
       50, 50, 50, 50, 50, 50, 50, 50,
        0,  0,  0,  0,  0,  0,  0,  0,
    )
    PST_MINOR = (
       -40,-30,-20,-20,-20,-20,-30,-40,
       -30,-10,  0,  5,  5,  0,-10,-30,
       -20,  5, 15, 18, 18, 15,  5,-20,
       -20,  8, 18, 25, 25, 18,  8,-20,
       -20,  5, 18, 25, 25, 18,  5,-20,
       -20,  8, 15, 18, 18, 15,  8,-20,
       -30,-10,  0,  0,  0,  0,-10,-30,
       -40,-30,-20,-20,-20,-20,-30,-40,
    )

    @classmethod
    def static_eval_white(cls, board: chess.Board) -> tuple[int, int | None]:
        if board.is_checkmate():
            return (-10000, -1) if board.turn == chess.WHITE else (10000, 1)
        if board.is_stalemate() or board.is_insufficient_material():
            return 0, None
        score = 0
        for sq, piece in board.piece_map().items():
            sign = 1 if piece.color == chess.WHITE else -1
            idx = sq if piece.color == chess.WHITE else chess.square_mirror(sq)
            base = PIECE_VALUES[piece.piece_type]
            bonus = 0
            if piece.piece_type == chess.PAWN:
                bonus = cls.PST_PAWN[idx]
            elif piece.piece_type in (chess.KNIGHT, chess.BISHOP):
                bonus = cls.PST_MINOR[idx]
            score += sign * (base + bonus)
        return score, None

    @classmethod
    def search_multipv(cls, board: chess.Board, depth: int = 2, multipv: int = 5) -> list[dict[str, Any]]:
        if board.is_game_over():
            w_cp, w_mate = cls.static_eval_white(board)
            return [{"pv": [], "white_cp": w_cp, "white_mate": w_mate}]

        mover = board.turn
        scored: list[tuple[int, chess.Move]] = []

        def alphabeta(b: chess.Board, d: int, alpha: int, beta: int) -> int:
            if d == 0 or b.is_game_over():
                w_cp, _ = cls.static_eval_white(b)
                return w_cp if b.turn == chess.WHITE else -w_cp
            best = -99999
            moves = sorted(b.legal_moves, key=lambda m: b.is_capture(m), reverse=True)
            for m in moves:
                b.push(m)
                val = -alphabeta(b, d - 1, -beta, -alpha)
                b.pop()
                if val > best:
                    best = val
                if best > alpha:
                    alpha = best
                if alpha >= beta:
                    break
            return best

        for m in board.legal_moves:
            board.push(m)
            val = -alphabeta(board, max(0, depth - 1), -99999, 99999)
            board.pop()
            w_cp = val if mover == chess.WHITE else -val
            scored.append((val, w_cp, m))

        scored.sort(key=lambda item: item[0], reverse=True)
        results = []
        for _mover_cp, w_cp, m in scored[:multipv]:
            w_mate = 1 if w_cp >= 9500 else (-1 if w_cp <= -9500 else None)
            results.append({"pv": [m], "white_cp": w_cp, "white_mate": w_mate})
        return results


class ChessEngineService:
    """Thread-safe Stockfish UCI service with MultiPV analysis, persona move play, and Game Review."""

    def __init__(self, project_root: Path, *, stockfish_override: str = "") -> None:
        self.project_root = Path(project_root)
        self._lock = threading.RLock()
        self._engine: chess.engine.SimpleEngine | None = None
        self._engine_path: Path | None = None
        self.stockfish_override = str(stockfish_override or "").strip()

    def set_stockfish_override(self, path: str) -> None:
        override = str(path or "").strip()
        with self._lock:
            if override == self.stockfish_override:
                return
            self.stockfish_override = override
            self._close_unlocked()

    @property
    def engine_name(self) -> str:
        path = discover_stockfish_binary(self.project_root, self.stockfish_override)
        if path is not None:
            return f"Stockfish ({path.name})"
        return "Python Fallback Engine"

    @property
    def has_stockfish(self) -> bool:
        return discover_stockfish_binary(self.project_root, self.stockfish_override) is not None

    def _ensure_engine(self) -> chess.engine.SimpleEngine | None:
        path = discover_stockfish_binary(self.project_root, self.stockfish_override)
        if path is None:
            return None
        if self._engine is not None and self._engine_path == path:
            try:
                self._engine.ping()
                return self._engine
            except Exception:
                self._close_unlocked()
        try:
            creationflags = getattr(subprocess_mod(), "CREATE_NO_WINDOW", 0)
            kwargs = {"creationflags": creationflags} if os.name == "nt" and creationflags else {}
            engine = chess.engine.SimpleEngine.popen_uci(str(path), **kwargs)
            engine.configure({"Threads": 1, "Hash": 64})
            self._engine = engine
            self._engine_path = path
            return engine
        except Exception:
            self._engine = None
            return None

    def _close_unlocked(self) -> None:
        if self._engine is not None:
            try:
                self._engine.quit()
            except Exception:
                try:
                    self._engine.close()
                except Exception:
                    pass
            self._engine = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def analyze_multipv(
        self,
        board: chess.Board,
        *,
        multipv: int = 5,
        time_limit: float | None = 0.08,
        depth: int | None = 12,
    ) -> list[dict[str, Any]]:
        """Return MultiPV lines sorted best-first for `board.turn`.

        Pass ``time_limit=None`` to search to a fixed ``depth`` only. That makes the
        result reproducible (same board -> same scores), which the game review needs;
        a wall-clock limit makes scores depend on machine load, so the same game would
        be graded differently from run to run.
        """
        if board.is_game_over():
            outcome = board.outcome()
            if outcome and outcome.winner == chess.WHITE:
                return [{"pv": [], "white_cp": 10000, "white_mate": 0}]
            if outcome and outcome.winner == chess.BLACK:
                return [{"pv": [], "white_cp": -10000, "white_mate": 0}]
            return [{"pv": [], "white_cp": 0, "white_mate": None}]

        legal_count = board.legal_moves.count()
        k = max(1, min(multipv, legal_count))

        with self._lock:
            engine = self._ensure_engine()
            if engine is None:
                return PurePythonFallbackEvaluator.search_multipv(board, depth=2, multipv=k)
            try:
                if time_limit is None:
                    limit = chess.engine.Limit(depth=depth) if depth else chess.engine.Limit(time=0.08)
                    # A fixed depth is only reproducible if the transposition table
                    # starts empty: stale entries from the previous position shift the
                    # search tree, so the same board scored differently on each run.
                    try:
                        engine.configure({"Clear Hash": None})
                    except Exception:
                        pass
                else:
                    limit = chess.engine.Limit(time=time_limit, depth=depth)
                raw = engine.analyse(board, limit, multipv=k)
                if isinstance(raw, dict):
                    raw = [raw]
                parsed = []
                for info in raw:
                    score = info.get("score")
                    pv = list(info.get("pv") or [])
                    if score is None:
                        continue
                    w_cp, w_mate = score_to_cp_and_mate(score, chess.WHITE)
                    parsed.append({"pv": pv, "white_cp": w_cp, "white_mate": w_mate})
                if parsed:
                    return parsed
            except Exception:
                self._close_unlocked()
        return PurePythonFallbackEvaluator.search_multipv(board, depth=2, multipv=k)

    def evaluate_position(self, board: chess.Board, *, time_limit: float = 0.06, depth: int = 11) -> dict[str, Any]:
        lines = self.analyze_multipv(board, multipv=3, time_limit=time_limit, depth=depth)
        return lines_to_eval_dict(board, lines)

    def choose_persona_move(
        self,
        board: chess.Board,
        persona: ChessPersona,
        *,
        custom_elo: int | None = None,
        relationship_state: dict[str, Any] | None = None,
        force_repertoire: bool = False,
        pre_lines: list[dict[str, Any]] | None = None,
        include_eval: bool = True,
        rng: random.Random | None = None,
    ) -> dict[str, Any]:
        """Select a move blending Stockfish strength with the anime girl's personality & Elo."""
        rng = rng or random.Random()
        legal_moves = list(board.legal_moves)
        if not legal_moves:
            raise ValueError("No legal moves available")

        effective_elo = int(custom_elo) if custom_elo and custom_elo > 0 else persona.elo
        effective_elo = max(400, min(2800, effective_elo))

        # Mood/affection modulation from BandoriPet relationship DB
        aggression = persona.aggression
        risk = persona.risk_appetite
        positional = persona.positional_weight
        if isinstance(relationship_state, dict):
            mood = str(relationship_state.get("mood") or "calm")
            if mood in ("angry", "annoyed"):
                aggression = min(1.0, aggression + 0.14)
                risk = min(1.0, risk + 0.10)
            elif mood in ("happy", "excited"):
                risk = min(1.0, risk + 0.08)
            elif mood in ("sad", "tired", "shy"):
                aggression = max(0.1, aggression - 0.10)

        # 1. Opening Repertoire Check (first 10 plies, or 14 plies in opening sparring mode)
        ply_count = len(board.move_stack)
        if (force_repertoire and ply_count < 14) or (ply_count < 10 and rng.random() < 0.78):
            pref_ecos = (
                persona.preferred_ecos_white
                if board.turn == chess.WHITE
                else persona.preferred_ecos_black
            )
            book_move = OPENING_BOOK.pick_repertoire_move(board, pref_ecos, rng=rng)
            if book_move is not None and book_move in board.legal_moves:
                san = board.san(book_move)
                ev = None
                if include_eval:
                    after = board.copy()
                    after.push(book_move)
                    ev = self.evaluate_position(after, time_limit=0.05, depth=10)
                return {
                    "move": book_move,
                    "uci": book_move.uci(),
                    "san": san,
                    "from_book": True,
                    "is_capture": board.is_capture(book_move),
                    "gives_check": board.gives_check(book_move),
                    "is_sacrifice": False,
                    "effective_elo": effective_elo,
                    "eval": ev,
                    "pre_lines": pre_lines,
                }

        # 2. MultiPV Engine Search scaled by Elo
        search_depth = max(3, min(16, int((effective_elo - 400) / 140) + 4))
        search_time = max(0.04, min(0.35, 0.04 + (effective_elo - 600) / 8000.0))
        multipv_count = 8 if effective_elo < 1500 else 6
        need_k = max(1, min(multipv_count, len(legal_moves)))
        if pre_lines is not None and len(pre_lines) >= need_k:
            lines = pre_lines
        else:
            lines = self.analyze_multipv(
                board,
                multipv=multipv_count,
                time_limit=search_time,
                depth=search_depth,
            )

        mover = board.turn
        opp_king_sq = board.king(not mover)
        opp_king_zone = chess.SquareSet(chess.BB_KING_ATTACKS[opp_king_sq]) if opp_king_sq is not None else chess.SquareSet()

        # Effective centipawn window scales inversely with Elo
        elo_window = max(14, int((2350 - effective_elo) * 0.13))
        cp_window = int(0.5 * persona.cp_window + 0.5 * elo_window)
        if custom_elo:
            cp_window = elo_window

        blunder_prob = max(0.0, min(0.28, (1850 - effective_elo) / 5500.0))
        if not custom_elo:
            blunder_prob = 0.5 * blunder_prob + 0.5 * persona.blunder_chance

        candidates: list[tuple[float, chess.Move, dict[str, Any]]] = []
        best_mover_cp = None

        for line in lines:
            pv = line.get("pv") or []
            if not pv:
                continue
            move = pv[0]
            if move not in board.legal_moves:
                continue
            w_cp, w_mate = line["white_cp"], line["white_mate"]
            mover_cp = w_cp if mover == chess.WHITE else -w_cp
            if best_mover_cp is None:
                best_mover_cp = mover_cp

            cp_loss = max(0, best_mover_cp - mover_cp)

            # Never deliberately walk into immediate mate unless forced
            if mover_cp <= -9000 and best_mover_cp > -5000:
                continue

            is_cap = board.is_capture(move)
            is_chk = board.gives_check(move)
            is_sac = detect_sacrifice(board, move)
            is_castle = board.is_castling(move)

            after = board.copy(stack=False)
            after.push(move)
            attacks_king_zone = bool(after.attacks(move.to_square) & opp_king_zone)

            # Style bonus in centipawn-equivalent units
            style_bonus = 0.0
            if is_chk:
                style_bonus += aggression * 34.0
            if attacks_king_zone:
                style_bonus += aggression * 22.0
            if is_cap:
                style_bonus += aggression * 16.0
            if is_sac and mover_cp >= -120:
                style_bonus += (risk - 0.35) * 65.0
            if move.to_square in CENTER_SQUARES:
                style_bonus += positional * 20.0
            elif move.to_square in EXTENDED_CENTER:
                style_bonus += positional * 10.0
            if is_castle:
                style_bonus += positional * 28.0
            if is_cap and material_balance_cp(board, mover) >= 200:
                style_bonus += positional * 18.0  # Simplify when ahead

            noise = rng.gauss(0, max(6.0, cp_window * 0.32))
            utility = -cp_loss + style_bonus + noise
            candidates.append((
                utility,
                move,
                {
                    "white_cp": w_cp,
                    "white_mate": w_mate,
                    "cp_loss": cp_loss,
                    "is_capture": is_cap,
                    "gives_check": is_chk,
                    "is_sacrifice": is_sac,
                },
            ))

        if not candidates:
            chosen = rng.choice(legal_moves)
            meta = {"is_capture": board.is_capture(chosen), "gives_check": board.gives_check(chosen), "is_sacrifice": False}
        else:
            # Occasional human-like slip for lower Elo personas
            if len(candidates) >= 3 and rng.random() < blunder_prob:
                pool = candidates[1:]
                _, chosen, meta = rng.choice(pool)
            else:
                candidates.sort(key=lambda item: item[0], reverse=True)
                _, chosen, meta = candidates[0]

        san = board.san(chosen)
        ev = None
        if include_eval:
            after_board = board.copy()
            after_board.push(chosen)
            ev = self.evaluate_position(after_board, time_limit=0.05, depth=10)

        return {
            "move": chosen,
            "uci": chosen.uci(),
            "san": san,
            "from_book": False,
            "is_capture": bool(meta.get("is_capture")),
            "gives_check": bool(meta.get("gives_check")),
            "is_sacrifice": bool(meta.get("is_sacrifice")),
            "effective_elo": effective_elo,
            "eval": ev,
            "pre_lines": lines,
        }

    def classify_move(
        self,
        board_before: chess.Board,
        move: chess.Move,
        *,
        pre_lines: list[dict[str, Any]] | None = None,
        post_lines: list[dict[str, Any]] | None = None,
        prev_move_was_opponent_error: bool = False,
        time_limit: float = 0.06,
        depth: int = 11,
    ) -> dict[str, Any]:
        """Classify a single move using Chess.com-style Win% loss, MultiPV gap, sacrifice & book rules."""
        mover = board_before.turn
        san = board_before.san(move)
        uci = move.uci()

        if pre_lines is None:
            pre_lines = self.analyze_multipv(board_before, multipv=3, time_limit=time_limit, depth=depth)

        board_after = board_before.copy()
        board_after.push(move)

        if post_lines is None:
            post_lines = self.analyze_multipv(board_after, multipv=2, time_limit=time_limit, depth=depth)

        best_info = pre_lines[0]
        pv_moves = best_info.get("pv") or []
        best_move = pv_moves[0] if pv_moves else move
        best_uci = best_move.uci()
        best_san = board_before.san(best_move) if best_move in board_before.legal_moves else san

        pre_w_cp, pre_w_mate = best_info["white_cp"], best_info["white_mate"]
        post_w_cp, post_w_mate = post_lines[0]["white_cp"], post_lines[0]["white_mate"]

        mover_cp_before = pre_w_cp if mover == chess.WHITE else -pre_w_cp
        mover_mate_before = (
            pre_w_mate if (mover == chess.WHITE or pre_w_mate is None) else -pre_w_mate
        )
        mover_cp_after = post_w_cp if mover == chess.WHITE else -post_w_cp
        mover_mate_after = (
            post_w_mate if (mover == chess.WHITE or post_w_mate is None) else -post_w_mate
        )

        win_before = cp_to_win_pct(mover_cp_before, mover_mate_before)
        win_after = cp_to_win_pct(mover_cp_after, mover_mate_after)
        win_loss = max(0.0, win_before - win_after)
        cp_loss = max(0, mover_cp_before - mover_cp_after)

        # Second-best candidate gap (for Brilliant / Great only-move detection)
        second_win_gap = 0.0
        if len(pre_lines) >= 2:
            sec_w_cp, sec_w_mate = pre_lines[1]["white_cp"], pre_lines[1]["white_mate"]
            sec_cp = sec_w_cp if mover == chess.WHITE else -sec_w_cp
            sec_mate = sec_w_mate if (mover == chess.WHITE or sec_w_mate is None) else -sec_w_mate
            second_win_gap = max(0.0, win_before - cp_to_win_pct(sec_cp, sec_mate))

        is_best_move = (move == best_move)
        is_sac = detect_sacrifice(board_before, move)
        ply_number = len(board_after.move_stack)
        is_book = ply_number <= 18 and OPENING_BOOK.is_book_position(board_after) and win_loss <= 4.5

        # Determine classification
        if is_book:
            cls_key = "book"
        elif (
            (is_best_move or win_loss <= 2.2)
            and is_sac
            and win_after >= 44.0
            and win_before <= 93.0
        ):
            cls_key = "brilliant"
        elif (
            (is_best_move or win_loss <= 1.8)
            and second_win_gap >= 11.5
            and win_after >= 40.0
            and win_before <= 91.0
        ):
            cls_key = "great"
        elif is_best_move or win_loss <= 0.9:
            cls_key = "best"
        elif win_loss <= 2.6:
            cls_key = "excellent"
        elif win_loss <= 5.5:
            cls_key = "good"
        elif (
            prev_move_was_opponent_error
            and win_before >= 64.0
            and 9.5 <= win_loss <= 24.0
            and win_after >= 40.0
        ):
            cls_key = "miss"
        elif win_loss <= 10.5:
            cls_key = "inaccuracy"
        elif win_loss <= 20.0:
            cls_key = "mistake"
        else:
            cls_key = "blunder"

        # Walking into forced mate from an unlost game is always a blunder
        if mover_mate_after is not None and mover_mate_after < 0 and (mover_mate_before is None or mover_mate_before > 0) and win_before >= 22.0:
            cls_key = "blunder"

        if cls_key in ("book", "best", "brilliant", "great"):
            move_acc = 100.0 if cls_key in ("book", "best", "brilliant") else max(96.0, win_loss_to_accuracy(win_loss))
        else:
            move_acc = win_loss_to_accuracy(win_loss)

        meta = CLASSIFICATION_META[cls_key]
        pv_san = _pv_to_san_list(board_before, pv_moves[:5])

        return {
            "ply": ply_number,
            "mover": "white" if mover == chess.WHITE else "black",
            "uci": uci,
            "san": san,
            "fen_before": board_before.fen(),
            "fen_after": board_after.fen(),
            "classification": cls_key,
            "badge": meta["badge"],
            "label_zh": meta["label_zh"],
            "label_en": meta["label_en"],
            "color": meta["color"],
            "accuracy": round(move_acc, 1),
            "cp_loss": int(cp_loss),
            "win_loss": round(win_loss, 2),
            "white_cp": post_w_cp,
            "white_mate": post_w_mate,
            "eval_text": format_eval_text(post_w_cp, post_w_mate),
            "white_win_pct": round(cp_to_win_pct(post_w_cp, post_w_mate), 2),
            "best_move_uci": best_uci,
            "best_move_san": best_san,
            "pv_san": pv_san,
            "is_sacrifice": is_sac,
            "is_capture": board_before.is_capture(move),
            "gives_check": board_before.gives_check(move),
            "is_key_moment": cls_key in ("brilliant", "great", "mistake", "miss", "blunder"),
        }

    def review_full_game(
        self,
        moves_uci: list[str],
        *,
        start_fen: str = chess.STARTING_FEN,
        existing_cache: dict[int, dict[str, Any]] | None = None,
        time_per_pos: float | None = None,
        depth: int = 11,
        on_progress: Callable[[int, int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Run full Chess.com-style Game Review across all plies of a game.

        Analysis is searched to a fixed ``depth`` (no wall-clock limit) so the same
        move list always produces the same grades. Pass ``time_per_pos`` to fall back
        to time-limited search, which is faster but not reproducible.

        ``existing_cache`` maps a ply index to a previously analysed position result;
        entries whose FEN still matches are reused instead of being re-searched.
        """
        board = chess.Board(start_fen)
        positions: list[chess.Board] = [board.copy()]
        applied_moves: list[chess.Move] = []
        for uci in moves_uci:
            m = chess.Move.from_uci(uci)
            if m not in board.legal_moves:
                break
            applied_moves.append(m)
            board.push(m)
            positions.append(board.copy())

        # Analyze each unique board position once with MultiPV=3 so position[i]'s analysis
        # serves as BOTH post_lines for move[i-1] AND pre_lines for move[i]!
        # `if cache is None` rather than `or {}`: an empty dict is falsy, so `or {}`
        # would silently hand back a fresh dict and never populate the caller's.
        cache = existing_cache if existing_cache is not None else {}
        pos_lines: list[list[dict[str, Any]]] = []
        total_pos = len(positions)
        for pos_idx, pos in enumerate(positions):
            if should_cancel is not None and should_cancel():
                raise ValueError("棋局已变化，已取消旧复盘")
            fen = pos.fen()
            cached = cache.get(fen)
            if isinstance(cached, dict) and cached.get("lines"):
                pos_lines.append(cached["lines"])
                if on_progress is not None:
                    on_progress(pos_idx + 1, total_pos)
                continue
            lines = self.analyze_multipv(pos, multipv=3, time_limit=time_per_pos, depth=depth)
            pos_lines.append(lines)
            cache[fen] = {"lines": lines}
            if on_progress is not None:
                on_progress(pos_idx + 1, total_pos)

        timeline: list[dict[str, Any]] = []
        counts: dict[str, dict[str, int]] = {
            "white": {k: 0 for k in ALL_CLASSES},
            "black": {k: 0 for k in ALL_CLASSES},
        }
        acc_buckets: dict[str, list[float]] = {"white": [], "black": []}
        phase_buckets: dict[str, dict[str, list[float]]] = {
            "white": {"opening": [], "middlegame": [], "endgame": []},
            "black": {"opening": [], "middlegame": [], "endgame": []},
        }
        cpl_buckets: dict[str, list[int]] = {"white": [], "black": []}

        prev_was_error = False
        for idx, move in enumerate(applied_moves):
            b_before = positions[idx]
            item = self.classify_move(
                b_before,
                move,
                pre_lines=pos_lines[idx],
                post_lines=pos_lines[idx + 1],
                prev_move_was_opponent_error=prev_was_error,
            )
            side = item["mover"]
            cls_key = item["classification"]
            counts[side][cls_key] += 1
            acc_buckets[side].append(float(item["accuracy"]))
            cpl_buckets[side].append(min(400, int(item["cp_loss"])))

            phase = _detect_game_phase(b_before, idx + 1)
            item["phase"] = phase
            phase_buckets[side][phase].append(float(item["accuracy"]))

            prev_was_error = cls_key in ("mistake", "blunder")
            timeline.append(item)

        white_acc = _aggregate_accuracy(acc_buckets["white"])
        black_acc = _aggregate_accuracy(acc_buckets["black"])

        opening_info = OPENING_BOOK.identify_game([m.uci() for m in applied_moves], start_fen=start_fen)
        key_moments = [m for m in timeline if m["is_key_moment"]][:12]

        return {
            "engine": self.engine_name,
            "opening": opening_info,
            "total_plies": len(timeline),
            "white": {
                "accuracy": white_acc,
                "acpl": round(sum(cpl_buckets["white"]) / len(cpl_buckets["white"]), 1) if cpl_buckets["white"] else 0.0,
                "estimated_elo": _estimate_performance_elo(white_acc, cpl_buckets["white"]),
                "phases": {
                    p: _aggregate_accuracy(vals) if vals else None
                    for p, vals in phase_buckets["white"].items()
                },
                "counts": counts["white"],
            },
            "black": {
                "accuracy": black_acc,
                "acpl": round(sum(cpl_buckets["black"]) / len(cpl_buckets["black"]), 1) if cpl_buckets["black"] else 0.0,
                "estimated_elo": _estimate_performance_elo(black_acc, cpl_buckets["black"]),
                "phases": {
                    p: _aggregate_accuracy(vals) if vals else None
                    for p, vals in phase_buckets["black"].items()
                },
                "counts": counts["black"],
            },
            "timeline": timeline,
            "key_moments": key_moments,
        }


def subprocess_mod():
    import subprocess
    return subprocess


def lines_to_eval_dict(board: chess.Board, lines: list[dict[str, Any]]) -> dict[str, Any]:
    top = lines[0]
    w_cp, w_mate = top["white_cp"], top["white_mate"]
    pv_moves = top["pv"]
    best_uci = pv_moves[0].uci() if pv_moves else ""
    best_san = board.san(pv_moves[0]) if pv_moves and pv_moves[0] in board.legal_moves else ""
    pv_san = _pv_to_san_list(board, pv_moves[:6])
    return {
        "white_cp": w_cp,
        "white_mate": w_mate,
        "eval_text": format_eval_text(w_cp, w_mate),
        "white_win_pct": round(cp_to_win_pct(w_cp, w_mate), 2),
        "best_move_uci": best_uci,
        "best_move_san": best_san,
        "pv_san": pv_san,
        "lines": lines,
    }


def _pv_to_san_list(board: chess.Board, moves: list[chess.Move]) -> list[str]:
    temp = board.copy(stack=False)
    sans: list[str] = []
    for m in moves:
        if m not in temp.legal_moves:
            break
        sans.append(temp.san(m))
        temp.push(m)
    return sans


def _detect_game_phase(board: chess.Board, ply: int) -> str:
    non_pawn_material = 0
    for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        non_pawn_material += (len(board.pieces(pt, chess.WHITE)) + len(board.pieces(pt, chess.BLACK))) * PIECE_VALUES[pt]
    if non_pawn_material <= 2600:
        return "endgame"
    if ply <= 16:
        return "opening"
    return "middlegame"


def _aggregate_accuracy(values: list[float]) -> float:
    if not values:
        return 100.0
    arith = sum(values) / len(values)
    harm_denom = sum(1.0 / max(5.0, v) for v in values)
    harm = len(values) / harm_denom if harm_denom > 0 else arith
    return round(0.55 * arith + 0.45 * harm, 1)


def _estimate_performance_elo(accuracy: float, cpls: list[int]) -> int:
    if not cpls:
        return 1500
    acpl = sum(cpls) / len(cpls)
    # Calibrated smooth mapping from Accuracy + ACPL to Chess.com-style Game Rating (400..2750)
    raw = 2850.0 - 21.5 * acpl + (accuracy - 80.0) * 14.0
    return int(round(max(400.0, min(2750.0, raw)), -1))
