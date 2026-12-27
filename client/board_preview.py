"""Pure helpers for the console's read-only chess board preview.

No tkinter and no python-chess dependency: the desktop client only talks to the
service over HTTP, so the history page receives FEN strings, SAN/UCI text and
metadata from the API and turns them into drawable primitives here.
"""
from __future__ import annotations

import re

FILES = "abcdefgh"
RANKS = "87654321"

_GLYPHS = {
    "wK": "♔", "wQ": "♕", "wR": "♖", "wB": "♗", "wN": "♘", "wP": "♙",
    "bK": "♚", "bQ": "♛", "bR": "♜", "bB": "♝", "bN": "♞", "bP": "♟",
}
_PIECE_FROM_CHAR = {
    "K": "wK", "Q": "wQ", "R": "wR", "B": "wB", "N": "wN", "P": "wP",
    "k": "bK", "q": "bQ", "r": "bR", "b": "bB", "n": "bN", "p": "bP",
}
_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")


def parse_fen_board(fen: str) -> dict[str, str]:
    """Parse the placement field of a FEN into ``square -> piece code``.

    Accepts a bare placement field or a full FEN (everything after the first
    space is ignored).  Raises ``ValueError`` when the placement is malformed.
    """
    if not isinstance(fen, str):
        raise ValueError("FEN 必须是字符串")
    text = fen.strip()
    if not text:
        raise ValueError("FEN 为空")
    placement = text.split()[0]
    rows = placement.split("/")
    if len(rows) != 8:
        raise ValueError("FEN 棋盘放置必须包含 8 行")
    board: dict[str, str] = {}
    for row_index, row in enumerate(rows):
        file_index = 0
        for ch in row:
            if ch in "12345678":
                file_index += int(ch)
            elif ch in _PIECE_FROM_CHAR:
                if file_index >= 8:
                    raise ValueError("FEN 某行超过 8 格")
                square = f"{FILES[file_index]}{RANKS[row_index]}"
                board[square] = _PIECE_FROM_CHAR[ch]
                file_index += 1
            else:
                raise ValueError(f"FEN 含非法字符：{ch!r}")
            if file_index > 8:
                raise ValueError("FEN 某行超过 8 格")
        if file_index != 8:
            raise ValueError("FEN 某行不足 8 格")
    return board


def piece_glyph(code: str) -> str:
    """Return the Unicode glyph for a piece code such as ``wK``/``bP``."""
    text = str(code or "").strip()
    if len(text) != 2:
        return ""
    return _GLYPHS.get(text[0].lower() + text[1].upper(), "")


def move_number_label(ply: int, san: str) -> str:
    """Format one SAN move with its move number, e.g. ``1. e4`` / ``1... e5``."""
    try:
        number = int(ply)
    except (TypeError, ValueError):
        raise ValueError("ply 必须是正整数") from None
    if number < 1:
        raise ValueError("ply 必须 >= 1")
    text = str(san or "").strip()
    if not text:
        raise ValueError("san 不能为空")
    if number % 2 == 1:
        return f"{(number + 1) // 2}. {text}"
    return f"{number // 2}... {text}"


def last_move_squares(uci: str) -> tuple[str, str] | None:
    """Return ``(from_square, to_square)`` for a UCI move, or None if invalid."""
    text = str(uci or "").strip().lower()
    if not _UCI_RE.fullmatch(text):
        return None
    origin, target = text[:2], text[2:4]
    if origin == target:
        return None
    return origin, target


def result_label(result: str, winner: str, user_color: str) -> str:
    """Human-readable result from the user's perspective."""
    res = str(result or "").strip()
    win = str(winner or "").strip().lower()
    side = str(user_color or "").strip().lower()
    if win == "draw" or res == "1/2-1/2":
        return "和棋"
    if res in ("", "*") or not win:
        return "未完成"
    if win in ("white", "black") and side in ("white", "black"):
        return "胜利" if win == side else "惜败"
    return "—"


def board_rows(board: dict[str, str]) -> list[list[str | None]]:
    """Return an 8x8 grid in display order: rank 8 at top, files a→h left→right."""
    grid: list[list[str | None]] = []
    for rank in RANKS:
        grid.append([board.get(f"{file}{rank}") if isinstance(board, dict) else None
                     for file in FILES])
    return grid
