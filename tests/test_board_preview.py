"""Headless tests for the console's read-only board preview helpers."""
from __future__ import annotations

import unittest

from client.board_preview import (
    board_rows,
    last_move_squares,
    move_number_label,
    parse_fen_board,
    piece_glyph,
    result_label,
)


START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


class FenParsingTests(unittest.TestCase):
    def test_starting_position_has_32_pieces(self):
        board = parse_fen_board(START_FEN)
        self.assertEqual(len(board), 32)
        self.assertEqual(board["a1"], "wR")
        self.assertEqual(board["e1"], "wK")
        self.assertEqual(board["d1"], "wQ")
        self.assertEqual(board["h2"], "wP")
        self.assertEqual(board["a8"], "bR")
        self.assertEqual(board["e8"], "bK")
        self.assertEqual(board["d7"], "bP")
        self.assertEqual(board["h7"], "bP")
        self.assertEqual(sum(1 for c in board.values() if c[0] == "w"), 16)
        self.assertEqual(sum(1 for c in board.values() if c[0] == "b"), 16)

    def test_complex_position_with_digits_and_extra_fields(self):
        fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
        board = parse_fen_board(fen)
        self.assertEqual(board["e5"], "bP")
        self.assertEqual(board["e4"], "wP")
        self.assertEqual(board["f3"], "wN")
        self.assertEqual(board["c6"], "bN")
        self.assertEqual(board["f1"], "wB")
        self.assertNotIn("g1", board)  # knight has left for f3
        self.assertEqual(board["a8"], "bR")
        self.assertNotIn("b8", board)  # knight has left for c6
        self.assertEqual(board["h8"], "bR")
        # A bare placement field (no side/castling clocks) is accepted too.
        self.assertEqual(parse_fen_board(fen.split()[0]), board)

    def test_sparse_endgame_position(self):
        board = parse_fen_board("8/8/8/8/8/8/8/4K2k w - - 0 1")
        self.assertEqual(board, {"e1": "wK", "h1": "bK"})
        self.assertEqual(parse_fen_board("4K3/8/8/8/8/8/8/8"), {"e8": "wK"})
        # Consecutive digits are just summed file spans (empty board here).
        self.assertEqual(parse_fen_board("8/8/8/8/8/8/8/44"), {})

    def test_invalid_fens_raise_value_error(self):
        bad = [
            "",
            "   ",
            "8/8/8/8/8/8/8",                    # only 7 rows
            "8/8/8/8/8/8/8/8/8",                # 9 rows
            "8/8/8/8/8/8/8/9",                  # row sums to 9
            "8/8/8/8/8/8/8/7",                  # row sums to 7
            "8/8/8/8/8/8/8/4X3",                # unknown piece letter
            "8/8/8/8/8/8/8/4K4P",               # row sums to 9
            "8/8/8/8/8/8/8/K7/8",               # 9 rows again
        ]
        for fen in bad:
            with self.subTest(fen=fen):
                with self.assertRaises(ValueError):
                    parse_fen_board(fen)
        with self.assertRaises(ValueError):
            parse_fen_board(None)  # type: ignore[arg-type]


class GlyphTests(unittest.TestCase):
    def test_all_piece_glyphs(self):
        expected = {
            "wK": "♔", "wQ": "♕", "wR": "♖", "wB": "♗", "wN": "♘", "wP": "♙",
            "bK": "♚", "bQ": "♛", "bR": "♜", "bB": "♝", "bN": "♞", "bP": "♟",
        }
        for code, glyph in expected.items():
            self.assertEqual(piece_glyph(code), glyph)
            self.assertEqual(piece_glyph(code.lower()), glyph)

    def test_unknown_codes_are_empty(self):
        for code in ("", "K", "wX", "xK", None, "wwK"):
            self.assertEqual(piece_glyph(code), "")


class MoveLabelTests(unittest.TestCase):
    def test_white_and_black_move_numbers(self):
        self.assertEqual(move_number_label(1, "e4"), "1. e4")
        self.assertEqual(move_number_label(2, "e5"), "1... e5")
        self.assertEqual(move_number_label(3, "Nf3"), "2. Nf3")
        self.assertEqual(move_number_label(4, "Nc6"), "2... Nc6")
        self.assertEqual(move_number_label(10, "Qh5"), "5... Qh5")
        self.assertEqual(move_number_label(9, "O-O"), "5. O-O")
        self.assertEqual(move_number_label(1, "  e4  "), "1. e4")

    def test_invalid_labels_raise(self):
        for ply in (0, -1, "x", None):
            with self.subTest(ply=ply), self.assertRaises(ValueError):
                move_number_label(ply, "e4")
        for san in ("", "   ", None):
            with self.subTest(san=san), self.assertRaises(ValueError):
                move_number_label(1, san)


class UciTests(unittest.TestCase):
    def test_last_move_squares(self):
        self.assertEqual(last_move_squares("e2e4"), ("e2", "e4"))
        self.assertEqual(last_move_squares("g1f3"), ("g1", "f3"))
        self.assertEqual(last_move_squares("e7e8q"), ("e7", "e8"))
        self.assertEqual(last_move_squares("a2a1n"), ("a2", "a1"))
        self.assertEqual(last_move_squares(" e2e4 "), ("e2", "e4"))

    def test_invalid_uci_returns_none(self):
        for uci in ("", "e2", "e2e9", "i2i4", "e2e2", "e2e4k", "e2e4x", "hello", None):
            with self.subTest(uci=uci):
                self.assertIsNone(last_move_squares(uci))


class ResultTests(unittest.TestCase):
    def test_result_labels(self):
        self.assertEqual(result_label("1-0", "white", "white"), "胜利")
        self.assertEqual(result_label("1-0", "white", "black"), "惜败")
        self.assertEqual(result_label("0-1", "black", "white"), "惜败")
        self.assertEqual(result_label("0-1", "black", "black"), "胜利")
        self.assertEqual(result_label("1/2-1/2", "draw", "white"), "和棋")
        self.assertEqual(result_label("1-0", "draw", "black"), "和棋")
        self.assertEqual(result_label("*", "", "white"), "未完成")
        self.assertEqual(result_label("*", "white", "white"), "未完成")
        self.assertEqual(result_label("1-0", "", "white"), "未完成")
        self.assertEqual(result_label("1-0", "white", ""), "—")
        self.assertEqual(result_label("1-0", "weird", "white"), "—")
        self.assertEqual(result_label("1-0", " WHITE ", "White"), "胜利")


class BoardRowsTests(unittest.TestCase):
    def test_display_orientation(self):
        board = parse_fen_board(START_FEN)
        rows = board_rows(board)
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(len(row) == 8 for row in rows))
        self.assertEqual(rows[0][0], "bR")   # a8 top-left
        self.assertEqual(rows[0][7], "bR")   # h8 top-right
        self.assertEqual(rows[7][0], "wR")   # a1 bottom-left
        self.assertEqual(rows[7][7], "wR")   # h1 bottom-right
        self.assertEqual(rows[7][4], "wK")   # e1
        self.assertEqual(rows[0][4], "bK")   # e8
        self.assertEqual(rows[6][4], "wP")   # e2
        self.assertEqual(rows[1][4], "bP")   # e7
        self.assertIsNone(rows[4][4])        # e4 empty

    def test_sparse_board_and_missing_input(self):
        rows = board_rows(parse_fen_board("8/8/8/8/8/8/8/4K2k"))
        self.assertEqual(rows[7][4], "wK")
        self.assertEqual(rows[7][7], "bK")
        self.assertEqual(sum(1 for row in rows for cell in row if cell), 2)
        self.assertEqual(board_rows({}), [[None] * 8 for _ in range(8)])


if __name__ == "__main__":
    unittest.main()
