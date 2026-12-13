"""Relationship scoring adapted from BANDORI-PET-REV; dedicated chess records."""
from contextlib import closing
import sqlite3

MOOD_LABELS = {
    "calm": "平静",
    "happy": "开心",
    "excited": "兴奋",
    "soft": "柔和",
    "concerned": "担心",
    "sad": "低落",
    "hurt": "受伤",
    "annoyed": "有点生气",
    "angry": "生气",
    "shy": "害羞",
    "thoughtful": "思考中",
    "surprised": "惊讶",
    "tired": "疲惫",
}
_POSITIVE_TERMS = (
    "谢谢",
    "感谢",
    "辛苦了",
    "喜欢你",
    "爱你",
    "想你",
    "可爱",
    "真好",
    "好棒",
    "厉害",
    "开心",
    "高兴",
    "抱抱",
)
_STRONG_AFFECTION_TERMS = ("喜欢你", "爱你", "最喜欢你", "想你", "抱抱")
_THANKS_TERMS = ("谢谢", "感谢", "辛苦了", "帮大忙")
_DISTRESS_TERMS = ("难过", "伤心", "痛苦", "害怕", "焦虑", "压力", "好累", "累死", "孤独", "失眠", "不开心")
_NEGATIVE_DIRECT_TERMS = ("讨厌你", "烦死你", "闭嘴", "滚", "笨蛋", "没用", "失望", "生气了")
_APOLOGY_TERMS = ("对不起", "抱歉", "不好意思", "我错了")

_ACTION_MOOD = {
    "smile": "happy",
    "gattsu": "excited",
    "jaan": "excited",
    "wink": "happy",
    "kandou": "soft",
    "sad": "sad",
    "cry": "sad",
    "angry": "annoyed",
    "pui": "annoyed",
    "thinking": "thoughtful",
    "nf": "thoughtful",
    "nnf": "thoughtful",
    "eeto": "thoughtful",
    "odoodo": "thoughtful",
    "shame": "shy",
    "surprised": "surprised",
    "scared": "surprised",
    "sleep": "tired",
}


def affection_label(value: int) -> str:
    if value >= 85:
        return "非常亲近"
    if value >= 70:
        return "亲近"
    if value >= 55:
        return "熟悉"
    if value >= 40:
        return "普通"
    if value >= 25:
        return "疏离"
    return "紧张"


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _mood_from_actions(actions: list[str]) -> str:
    for action in reversed(actions or []):
        key = str(action or "").strip().lower().strip("[]")
        if key in _ACTION_MOOD:
            return _ACTION_MOOD[key]
    return ""


def analyze_interaction(user_text: str, actions: list[str] | None = None) -> dict:
    text = str(user_text or "")
    affection_delta = 0
    trust_delta = 0
    familiarity_delta = 1 if text.strip() else 0
    mood = _mood_from_actions(actions or [])
    mood_intensity = None
    reasons = []

    if _contains_any(text, _STRONG_AFFECTION_TERMS):
        affection_delta += 5
        trust_delta += 2
        mood = "shy" if not mood else mood
        mood_intensity = 70
        reasons.append("用户表达了亲近感")
    elif _contains_any(text, _POSITIVE_TERMS):
        affection_delta += 2
        trust_delta += 1
        mood = "happy" if not mood else mood
        mood_intensity = 55
        reasons.append("用户语气积极")

    if _contains_any(text, _THANKS_TERMS):
        affection_delta += 1
        trust_delta += 2
        mood = "soft" if not mood else mood
        mood_intensity = max(mood_intensity or 0, 45) or None
        reasons.append("用户表达感谢")

    if _contains_any(text, _DISTRESS_TERMS):
        trust_delta += 1
        mood = "concerned"
        mood_intensity = 65
        reasons.append("用户表达了压力或低落")

    if _contains_any(text, _NEGATIVE_DIRECT_TERMS):
        affection_delta -= 5
        trust_delta -= 3
        mood = "hurt"
        mood_intensity = 70
        reasons.append("用户语气伤人")

    if _contains_any(text, _APOLOGY_TERMS):
        affection_delta += 1
        trust_delta += 2
        mood = "soft" if mood in {"hurt", "annoyed", "angry", ""} else mood
        mood_intensity = max(mood_intensity or 0, 45) or None
        reasons.append("用户表达歉意")

    if not mood:
        mood = "calm"
    if mood_intensity is None:
        mood_intensity = 35 if reasons else 24

    return {
        "affection_delta": affection_delta,
        "trust_delta": trust_delta,
        "familiarity_delta": familiarity_delta,
        "mood": mood,
        "mood_intensity": mood_intensity,
        "reason": "；".join(reasons) or "普通互动",
        "memories": [],
    }




class Relationships:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS relationships (
                player TEXT, character TEXT, affection INTEGER DEFAULT 50, trust INTEGER DEFAULT 50,
                familiarity INTEGER DEFAULT 20, mood TEXT DEFAULT 'calm', mood_intensity INTEGER DEFAULT 30,
                PRIMARY KEY(player, character))""")

    def snapshot(self, player, character):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("""SELECT affection, trust, familiarity, mood, mood_intensity
                             FROM relationships WHERE player=? AND character=?""", (player, character)).fetchone()
        state = dict(row) if row else dict(affection=50, trust=50, familiarity=20, mood="calm", mood_intensity=30)
        state["mood_label"] = MOOD_LABELS.get(state["mood"], "平静")
        state["affection_label"] = affection_label(state["affection"])
        return state

    def record(self, player, character, text, action, bonus):
        delta = analyze_interaction(text, [action])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO relationships(player, character) VALUES (?, ?)", (player, character))
            db.execute("""UPDATE relationships SET
                affection=max(0,min(100,affection+?)), trust=max(0,min(100,trust+?)),
                familiarity=min(100,familiarity+?), mood=?, mood_intensity=?
                WHERE player=? AND character=?""", (
                max(-5, min(5, delta["affection_delta"] + bonus)), delta["trust_delta"],
                int(bool(text or bonus)), delta["mood"], delta["mood_intensity"], player, character))
        return self.snapshot(player, character)
