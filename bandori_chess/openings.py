"""Curated ECO Chess Opening Book & Character Opening Repertoire Matcher."""
from __future__ import annotations

import random
import chess


# Sequence of UCI or SAN moves -> (ECO, Chinese Name, English Name)
RAW_OPENINGS: list[tuple[str, str, str, str]] = [
    ("A00", "格罗布开局", "Grob Opening", "g4"),
    ("A01", "拉尔森开局", "Nimzowitsch-Larsen Attack", "b3"),
    ("A02", "伯德开局", "Bird's Opening", "f4"),
    ("A04", "列蒂开局", "Réti Opening", "Nf3"),
    ("A05", "列蒂开局：王翼印度攻击", "King's Indian Attack", "Nf3 Nf6 g3"),
    ("A10", "英国式开局", "English Opening", "c4"),
    ("A15", "英国式开局：盎格鲁-印度防御", "English: Anglo-Indian", "c4 Nf6"),
    ("A20", "英国式开局：反西西里体系", "English: King's English", "c4 e5"),
    ("A22", "英国式开局：不莱梅体系", "English: Bremen System", "c4 e5 Nc3 Nf6 g3"),
    ("A30", "英国式开局：对称变例", "English: Symmetrical", "c4 c5"),
    ("A40", "后兵开局", "Queen's Pawn Opening", "d4"),
    ("A45", "特罗姆波夫斯基攻击", "Trompowsky Attack", "d4 Nf6 Bg5"),
    ("A46", "伦敦体系", "London System", "d4 Nf6 Nf3 e6 Bf4"),
    ("A48", "伦敦体系：古印度结构", "London System (KID)", "d4 Nf6 Bf4 g6"),
    ("A52", "布达佩斯弃兵", "Budapest Gambit", "d4 Nf6 c4 e5"),
    ("A57", "奔科弃兵", "Benko Gambit", "d4 Nf6 c4 c5 d5 b5"),
    ("A80", "荷兰防御", "Dutch Defense", "d4 f5"),
    ("A85", "荷兰防御：列宁格勒变例", "Dutch: Leningrad", "d4 f5 c4 Nf6 g3 g6"),
    ("B00", "尼姆佐维奇防御", "Nimzowitsch Defense", "e4 Nc6"),
    ("B01", "斯堪的纳维亚防御", "Scandinavian Defense", "e4 d5"),
    ("B01", "斯堪的纳维亚防御：现代变例", "Scandinavian: Modern", "e4 d5 exd5 Nf6"),
    ("B01", "斯堪的纳维亚防御：主变", "Scandinavian: Main Line", "e4 d5 exd5 Qxd5 Nc3 Qa5"),
    ("B02", "阿廖欣防御", "Alekhine's Defense", "e4 Nf6"),
    ("B06", "现代防御", "Modern Defense", "e4 g6 d4 Bg7"),
    ("B07", "皮尔茨防御", "Pirc Defense", "e4 d6 d4 Nf6 Nc3 g6"),
    ("B10", "卡罗-卡恩防御", "Caro-Kann Defense", "e4 c6"),
    ("B12", "卡罗-卡恩防御：推进变例", "Caro-Kann: Advance", "e4 c6 d4 d5 e5"),
    ("B13", "卡罗-卡恩防御：兑换变例", "Caro-Kann: Exchange", "e4 c6 d4 d5 exd5 cxd5"),
    ("B18", "卡罗-卡恩防御：古典变例", "Caro-Kann: Classical", "e4 c6 d4 d5 Nc3 dxe4 Nxe4 Bf5"),
    ("B20", "西西里防御", "Sicilian Defense", "e4 c5"),
    ("B21", "西西里防御：史密斯-莫拉弃兵", "Sicilian: Smith-Morra Gambit", "e4 c5 d4 cxd4 c3"),
    ("B22", "西西里防御：阿拉宾变例", "Sicilian: Alapin", "e4 c5 c3"),
    ("B23", "西西里防御：封闭变例", "Sicilian: Closed", "e4 c5 Nc3"),
    ("B27", "西西里防御：加速龙式", "Sicilian: Accelerated Dragon", "e4 c5 Nf3 Nc6 d4 cxd4 Nxd4 g6"),
    ("B30", "西西里防御：罗索里莫变例", "Sicilian: Rossolimo", "e4 c5 Nf3 Nc6 Bb5"),
    ("B33", "西西里防御：斯维什尼科夫变例", "Sicilian: Sveshnikov", "e4 c5 Nf3 Nc6 d4 cxd4 Nxd4 Nf6 Nc3 e5"),
    ("B50", "西西里防御：现代主变", "Sicilian: Open", "e4 c5 Nf3 d6 d4 cxd4 Nxd4"),
    ("B70", "西西里防御：龙式变例", "Sicilian: Dragon Variation", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 g6"),
    ("B80", "西西里防御：舍弗宁根变例", "Sicilian: Scheveningen", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 e6"),
    ("B90", "西西里防御：奈道夫变例", "Sicilian: Najdorf Variation", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6"),
    ("C00", "法兰西防御", "French Defense", "e4 e6"),
    ("C02", "法兰西防御：推进变例", "French: Advance", "e4 e6 d4 d5 e5"),
    ("C03", "法兰西防御：塔拉什变例", "French: Tarrasch", "e4 e6 d4 d5 Nd2"),
    ("C11", "法兰西防御：古典变例", "French: Classical", "e4 e6 d4 d5 Nc3 Nf6"),
    ("C15", "法兰西防御：温纳维尔变例", "French: Winawer", "e4 e6 d4 d5 Nc3 Bb4"),
    ("C20", "王兵开局", "King's Pawn Game", "e4 e5"),
    ("C21", "中心开局 / 丹麦弃兵", "Danish Gambit", "e4 e5 d4 exd4 c3"),
    ("C23", "象开局", "Bishop's Opening", "e4 e5 Bc4"),
    ("C25", "维也纳开局", "Vienna Game", "e4 e5 Nc3"),
    ("C29", "维也纳弃兵", "Vienna Gambit", "e4 e5 Nc3 Nf6 f4"),
    ("C30", "王翼弃兵", "King's Gambit", "e4 e5 f4"),
    ("C33", "王翼接受弃兵", "King's Gambit Accepted", "e4 e5 f4 exf4"),
    ("C40", "王翼马开局", "King's Knight Opening", "e4 e5 Nf3"),
    ("C41", "菲利道尔防御", "Philidor Defense", "e4 e5 Nf3 d6"),
    ("C42", "俄罗斯防御（彼得罗夫防御）", "Petrov's Defense", "e4 e5 Nf3 Nf6"),
    ("C42", "斯塔福德弃兵", "Stafford Gambit", "e4 e5 Nf3 Nf6 Nxe5 Nc6"),
    ("C44", "苏格兰开局", "Scotch Game", "e4 e5 Nf3 Nc6 d4"),
    ("C45", "苏格兰开局：主变", "Scotch Game: Main Line", "e4 e5 Nf3 Nc6 d4 exd4 Nxd4"),
    ("C47", "四马开局", "Four Knights Game", "e4 e5 Nf3 Nc6 Nc3 Nf6"),
    ("C50", "意大利开局", "Italian Game", "e4 e5 Nf3 Nc6 Bc4"),
    ("C50", "安静意大利（钢琴开局）", "Giuoco Piano", "e4 e5 Nf3 Nc6 Bc4 Bc5 c3"),
    ("C51", "伊文思弃兵", "Evans Gambit", "e4 e5 Nf3 Nc6 Bc4 Bc5 b4"),
    ("C55", "双马防御", "Two Knights Defense", "e4 e5 Nf3 Nc6 Bc4 Nf6"),
    ("C57", "双马防御：煎肝攻击", "Fried Liver Attack", "e4 e5 Nf3 Nc6 Bc4 Nf6 Ng5 d5 exd5 Nxd5 Nxf7"),
    ("C60", "西班牙开局（鲁伊·洛佩斯）", "Ruy Lopez", "e4 e5 Nf3 Nc6 Bb5"),
    ("C65", "西班牙开局：柏林防御", "Ruy Lopez: Berlin Defense", "e4 e5 Nf3 Nc6 Bb5 Nf6"),
    ("C68", "西班牙开局：兑换变例", "Ruy Lopez: Exchange", "e4 e5 Nf3 Nc6 Bb5 a6 Bxc6"),
    ("C78", "西班牙开局：莫菲防御主变", "Ruy Lopez: Morphy Defense", "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O"),
    ("C89", "西班牙开局：马歇尔弃兵", "Ruy Lopez: Marshall Attack", "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 O-O c3 d5"),
    ("D00", "后兵对称开局", "Queen's Pawn Game", "d4 d5"),
    ("D02", "伦敦体系（对称后兵）", "London System", "d4 d5 Nf3 Nf6 Bf4"),
    ("D06", "后翼弃兵", "Queen's Gambit", "d4 d5 c4"),
    ("D10", "斯拉夫防御", "Slav Defense", "d4 d5 c4 c6"),
    ("D20", "后翼接受弃兵", "Queen's Gambit Accepted", "d4 d5 c4 dxc4"),
    ("D30", "后翼弃兵拒却", "Queen's Gambit Declined", "d4 d5 c4 e6"),
    ("D35", "后翼弃兵拒却：兑换变例", "QGD: Exchange Variation", "d4 d5 c4 e6 Nc3 Nf6 cxd5 exd5"),
    ("D43", "半斯拉夫防御", "Semi-Slav Defense", "d4 d5 c4 c6 Nf3 Nf6 Nc3 e6"),
    ("D85", "格林菲尔德防御", "Grünfeld Defense", "d4 Nf6 c4 g6 Nc3 d5"),
    ("E00", "卡塔兰开局", "Catalan Opening", "d4 Nf6 c4 e6 g3"),
    ("E12", "新印度防御", "Queen's Indian Defense", "d4 Nf6 c4 e6 Nf3 b6"),
    ("E20", "尼姆佐-印度防御", "Nimzo-Indian Defense", "d4 Nf6 c4 e6 Nc3 Bb4"),
    ("E60", "古印度防御", "King's Indian Defense", "d4 Nf6 c4 g6"),
    ("E90", "古印度防御：古典主变", "King's Indian: Classical", "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O"),
]


class OpeningBook:
    def __init__(self) -> None:
        self._by_epd: dict[str, tuple[str, str, str]] = {}
        self._continuations: dict[str, list[tuple[str, str, str, str]]] = {}
        self._build()

    def _build(self) -> None:
        for eco, zh, en, line in RAW_OPENINGS:
            board = chess.Board()
            valid = True
            for token in line.split():
                try:
                    prev_epd = board.epd()
                    move = board.parse_san(token)
                    san = board.san(move)
                    uci = move.uci()
                    self._continuations.setdefault(prev_epd, []).append((uci, san, eco, zh))
                    board.push(move)
                except ValueError:
                    valid = False
                    break
            if valid:
                self._by_epd[board.epd()] = (eco, zh, en)

    def identify_board(self, board: chess.Board) -> dict[str, str] | None:
        hit = self._by_epd.get(board.epd())
        if not hit:
            return None
        return {"eco": hit[0], "name_zh": hit[1], "name_en": hit[2]}

    def identify_game(self, moves_uci: list[str], start_fen: str = chess.STARTING_FEN) -> dict[str, str]:
        board = chess.Board(start_fen)
        latest = {"eco": "A00", "name_zh": "标准开局", "name_en": "Starting Position"}
        if start_fen != chess.STARTING_FEN:
            return {"eco": "---", "name_zh": "自定义局面", "name_en": "Custom Position"}
        for uci in moves_uci[:28]:
            try:
                move = chess.Move.from_uci(uci)
                if move not in board.legal_moves:
                    break
                board.push(move)
                hit = self._by_epd.get(board.epd())
                if hit:
                    latest = {"eco": hit[0], "name_zh": hit[1], "name_en": hit[2]}
            except ValueError:
                break
        return latest

    def is_book_position(self, board: chess.Board) -> bool:
        return board.epd() in self._by_epd

    def describe_ecos(self, ecos: tuple[str, ...] | list[str]) -> list[dict[str, str]]:
        seen: set[str] = set()
        items: list[dict[str, str]] = []
        for prefix in ecos or ():
            code = str(prefix or "").strip().upper()
            if not code:
                continue
            hit = next((row for row in RAW_OPENINGS if row[0] == code), None)
            if hit is None:
                hit = next((row for row in RAW_OPENINGS if row[0].startswith(code)), None)
            if hit and hit[0] not in seen:
                seen.add(hit[0])
                items.append({"eco": hit[0], "name_zh": hit[1], "name_en": hit[2]})
        return items

    def suggest_book_continuations(
        self,
        board: chess.Board,
        preferred_ecos: tuple[str, ...] = (),
    ) -> list[dict[str, str]]:
        options = self._continuations.get(board.epd(), [])
        if not options:
            return []
        legal_ucis = {m.uci() for m in board.legal_moves}
        valid = [item for item in options if item[0] in legal_ucis]
        if not valid:
            return []
        if preferred_ecos:
            fav = [
                item for item in valid
                if any(item[2].startswith(prefix) for prefix in preferred_ecos)
            ]
            if fav:
                valid = fav
        seen_uci: set[str] = set()
        result: list[dict[str, str]] = []
        for uci, san, eco, zh in valid:
            if uci not in seen_uci:
                seen_uci.add(uci)
                result.append({"uci": uci, "san": san, "eco": eco, "name_zh": zh})
        return result

    def pick_repertoire_move(
        self,
        board: chess.Board,
        preferred_ecos: tuple[str, ...] = (),
        rng: random.Random | None = None,
    ) -> chess.Move | None:
        options = self._continuations.get(board.epd(), [])
        if not options:
            return None
        rng = rng or random.Random()
        legal_ucis = {m.uci() for m in board.legal_moves}
        candidates = [item for item in options if item[0] in legal_ucis]
        if not candidates:
            return None
        if preferred_ecos:
            fav = [
                item
                for item in candidates
                if any(item[2].startswith(prefix) for prefix in preferred_ecos)
            ]
            if fav:
                chosen = rng.choice(fav)
                return chess.Move.from_uci(chosen[0])
        chosen = rng.choice(candidates)
        return chess.Move.from_uci(chosen[0])


OPENING_BOOK = OpeningBook()
