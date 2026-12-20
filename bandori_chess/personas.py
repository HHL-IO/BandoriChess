"""Chess profiles for locally installed WebGL players."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import random
from typing import Any

from bandori_chess.openings import OPENING_BOOK


@dataclass(frozen=True)
class ChessPersona:
    character: str
    display_name: str
    band_id: str
    band_name: str
    elo: int
    style_title: str
    style_summary: str
    accent_color: str
    aggression: float = 0.5          # 0..1: checks, king attack, captures
    risk_appetite: float = 0.4       # 0..1: gambits, sacrifices, sharp lines
    positional_weight: float = 0.5   # 0..1: center control, structure, endgame squeeze
    cp_window: int = 45              # Centipawn window among MultiPV candidates for style flavor
    blunder_chance: float = 0.04     # Occasional human-like slip probability
    preferred_ecos_white: tuple[str, ...] = ("C50", "D06")
    preferred_ecos_black: tuple[str, ...] = ("B20", "D30")
    action_map: dict[str, str] = field(default_factory=dict)
    quotes: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "character": self.character,
            "display_name": self.display_name,
            "band_id": self.band_id,
            "band_name": self.band_name,
            "elo": self.elo,
            "style_title": self.style_title,
            "style_summary": self.style_summary,
            "accent_color": self.accent_color,
            "aggression": round(self.aggression, 2),
            "risk_appetite": round(self.risk_appetite, 2),
            "positional_weight": round(self.positional_weight, 2),
            "preferred_ecos_white": list(self.preferred_ecos_white),
            "preferred_ecos_black": list(self.preferred_ecos_black),
            "signature_openings_white": OPENING_BOOK.describe_ecos(self.preferred_ecos_white),
            "signature_openings_black": OPENING_BOOK.describe_ecos(self.preferred_ecos_black),
        }


DEFAULT_ACTION_MAP: dict[str, str] = {
    "greeting": "smile",
    "thinking": "thinking",
    "brilliant_user": "surprised",
    "great_user": "kandou",
    "good_user": "smile",
    "inaccuracy_user": "wink",
    "mistake_user": "kime",
    "blunder_user": "smile",
    "ai_check": "kime",
    "ai_capture": "serious",
    "winning": "smile",
    "losing": "thinking",
    "user_win": "kandou",
    "ai_win": "kime",
    "draw": "smile",
    "draw_accept": "smile",
    "draw_decline": "serious",
    "takeback": "wink",
    "hint": "thinking",
}


def build_generic_quotes(display_name: str) -> dict[str, tuple[str, ...]]:
    return {
        "greeting": (f"准备好开始对局了吗？和{display_name}好好下一盘国际象棋吧！[smile]",),
        "brilliant_user": ("哇……这一步妙手真的太精彩了！完全没算到你会这么走！[surprised]",),
        "great_user": ("好敏锐的一手，局势一下子变得紧张起来了呢。[kandou]",),
        "good_user": ("很稳健的一步棋呢，那我也要认真思考对策了。[thinking]",),
        "inaccuracy_user": ("唔，刚才这一步是不是稍微留下了一点破绽呢？[wink]",),
        "mistake_user": ("抓到机会了！这处防线好像松动了哦。[kime]",),
        "blunder_user": ("诶？！这么重要的位置漏掉了吗？那我就不客气咯！[smile]",),
        "ai_check": ("将军！看看要怎么化解这一击吧！[kime]",),
        "ai_capture": ("这颗棋子我就先收下啦。[serious]",),
        "user_win": ("好厉害，是我输了……下次对局我一定会更努力的！[kandou]",),
        "ai_win": ("嘿嘿，这局是我赢下咯！要不要再来复盘看看刚才的关键处？[smile]",),
        "draw": ("势均力敌的平局呢，下得很过瘾！[smile]",),
        "draw_decline": ("局面还很有悬念呢，我们再继续较量几步吧！[serious]",),
        "takeback": ("好呀，退回一步重新思考也没关系哦。[wink]",),
        "hint": ("先观察一下中心控制权和双方没有被保护好的棋子吧。[thinking]",),
    }


class PersonaCatalog:
    def __init__(self, assets: Path, profiles: list[dict], outfits: dict):
        self.assets = assets
        self.outfits = outfits
        self._lore_cache: dict[str, tuple[tuple, str]] = {}
        self._personas = {p["character"]: ChessPersona(**p) for p in profiles if p["character"] in outfits}
        if not self._personas:
            self._personas["lin"] = ChessPersona(
                character="lin", display_name="小凛", band_id="demo", band_name="演示棋手",
                elo=1350, style_title="均衡型", style_summary="争夺中心，稳步展开。",
                accent_color="#9684ed", action_map=DEFAULT_ACTION_MAP, quotes=build_generic_quotes("小凛"),
            )
        self.default = "soyo" if "soyo" in self._personas else next(iter(self._personas))

    def get(self, character: str) -> ChessPersona:
        if character not in self._personas:
            raise ValueError("该棋手没有已安装的新版模型，请重新选择")
        return self._personas[character]

    def lore(self, character: str) -> str:
        char_id = self.get(character).character
        folder = self.assets / "characters" / char_id
        files = (folder / "soul.md", folder / "profile.md")
        sig = tuple((f.stat().st_mtime_ns, f.stat().st_size) if f.is_file() else None for f in files)
        cached = self._lore_cache.get(char_id)
        if cached is not None and cached[0] == sig:
            return cached[1]
        text = "\n".join(f.read_text("utf-8-sig") for f, s in zip(files, sig) if s is not None)
        self._lore_cache[char_id] = (sig, text)
        return text

    def costumes(self, character: str) -> dict[str, str]:
        return {x["id"]: x["name"] for x in self.outfits.get(character, [])}

    def list_all(self) -> list[dict]:
        return [dict(p.to_public_dict(), costumes=self.outfits.get(k, [])) for k, p in self._personas.items()]

    def list_bands(self) -> list[dict]:
        bands = {}
        for p in self._personas.values():
            band = bands.setdefault(p.band_id, {"id": p.band_id, "display": p.band_name, "characters": []})
            band["characters"].append(p.character)
        return list(bands.values())

    def pick_offline_line(self, character: str, event_key: str) -> tuple[str, str]:
        persona = self.get(character)
        candidates = persona.quotes.get(event_key) or persona.quotes.get("good_user") or ("嗯，轮到下一步了。[smile]",)
        raw = random.choice(candidates)
        action = persona.action_map.get(event_key, "smile")
        # Extract trailing [tag] if present
        if "[" in raw and raw.endswith("]"):
            idx = raw.rfind("[")
            tag = raw[idx + 1 : -1].strip()
            if tag:
                action = tag
        return raw, action
