"""Relationship scoring adapted from BANDORI-PET-REV; dedicated chess records."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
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

# Columns added after the original match_history schema.  Existing local
# databases are upgraded in place with ALTER TABLE so history survives updates.
MATCH_EXTRA_COLUMNS: dict[str, str] = {
    "moves_json": "TEXT DEFAULT '[]'",
    "forked_from": "TEXT DEFAULT ''",
    "source_ply": "INTEGER DEFAULT 0",
    "time_control": "TEXT DEFAULT ''",
    "custom_elo": "INTEGER",
    "costume": "TEXT DEFAULT ''",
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
            db.execute("""CREATE TABLE IF NOT EXISTS match_history (
                match_key TEXT PRIMARY KEY, played_at TEXT, character TEXT, display_name TEXT,
                user_color TEXT, elo INTEGER, opening_name TEXT, result TEXT, winner TEXT,
                reason_zh TEXT, plies INTEGER, accuracy REAL, start_fen TEXT, pgn TEXT,
                mistakes_json TEXT)""")
            existing = {row[1] for row in db.execute("PRAGMA table_info(match_history)")}
            for name, ddl in MATCH_EXTRA_COLUMNS.items():
                if name not in existing:
                    db.execute(f"ALTER TABLE match_history ADD COLUMN {name} {ddl}")
            db.execute("""CREATE TABLE IF NOT EXISTS wardrobe_prefs (
                character TEXT PRIMARY KEY, costume TEXT DEFAULT '', random_costume INTEGER DEFAULT 0)""")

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

    def save_match(self, entry: dict) -> None:
        incoming_mistakes = list(entry.get("mistakes") or [])
        match_key = str(entry["match_key"])
        with closing(sqlite3.connect(self.path)) as db, db:
            prev_row = db.execute(
                "SELECT mistakes_json FROM match_history WHERE match_key=?", (match_key,)
            ).fetchone()
            if prev_row and prev_row[0]:
                try:
                    prev_list = json.loads(prev_row[0])
                except ValueError:
                    prev_list = []
                solved_by_ply = {
                    int(m["ply"]): m
                    for m in prev_list
                    if isinstance(m, dict) and m.get("solved") and "ply" in m
                }
                for m in incoming_mistakes:
                    old = solved_by_ply.get(int(m.get("ply", -1)))
                    if old and not m.get("solved"):
                        m["solved"] = True
                        if old.get("solved_at"):
                            m["solved_at"] = old["solved_at"]
                        if old.get("solved_san"):
                            m["solved_san"] = old["solved_san"]
            mistakes_raw = json.dumps(incoming_mistakes, ensure_ascii=False)
            moves_raw = json.dumps(list(entry.get("moves") or []), ensure_ascii=False)
            raw_custom_elo = entry.get("custom_elo")
            custom_elo = int(raw_custom_elo) if raw_custom_elo else None
            db.execute(
                """INSERT OR REPLACE INTO match_history (
                    match_key, played_at, character, display_name, user_color, elo,
                    opening_name, result, winner, reason_zh, plies, accuracy,
                    start_fen, pgn, mistakes_json, moves_json, forked_from, source_ply,
                    time_control, custom_elo, costume
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    match_key,
                    str(entry.get("played_at") or ""),
                    str(entry.get("character") or ""),
                    str(entry.get("display_name") or ""),
                    str(entry.get("user_color") or "white"),
                    int(entry.get("elo") or 1200),
                    str(entry.get("opening_name") or "标准开局"),
                    str(entry.get("result") or "*"),
                    str(entry.get("winner") or ""),
                    str(entry.get("reason_zh") or ""),
                    int(entry.get("plies") or 0),
                    float(entry["accuracy"]) if entry.get("accuracy") is not None else None,
                    str(entry.get("start_fen") or ""),
                    str(entry.get("pgn") or ""),
                    mistakes_raw,
                    moves_raw,
                    str(entry.get("forked_from") or ""),
                    int(entry.get("source_ply") or 0),
                    str(entry.get("time_control") or ""),
                    custom_elo,
                    str(entry.get("costume") or ""),
                ),
            )
            db.execute(
                """DELETE FROM match_history WHERE match_key NOT IN (
                    SELECT match_key FROM match_history ORDER BY rowid DESC LIMIT 80
                )"""
            )

    def mark_mistake_solved(self, match_key: str, ply: int, solved_san: str = "") -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute(
                "SELECT mistakes_json FROM match_history WHERE match_key=?", (str(match_key),)
            ).fetchone()
            if not row:
                return False
            try:
                mistakes = json.loads(row[0] or "[]")
            except ValueError:
                return False
            updated = False
            for m in mistakes:
                if isinstance(m, dict) and int(m.get("ply", -1)) == int(ply):
                    m["solved"] = True
                    m["solved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                    if solved_san:
                        m["solved_san"] = str(solved_san)
                    updated = True
                    break
            if updated:
                db.execute(
                    "UPDATE match_history SET mistakes_json=? WHERE match_key=?",
                    (json.dumps(mistakes, ensure_ascii=False), str(match_key)),
                )
            return updated

    def get_match(self, match_key: str) -> dict | None:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM match_history WHERE match_key=?", (str(match_key),)).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["mistakes"] = json.loads(item.pop("mistakes_json", "[]") or "[]")
        except ValueError:
            item["mistakes"] = []
        try:
            item["moves"] = json.loads(item.pop("moves_json", "[]") or "[]")
        except ValueError:
            item["moves"] = []
        return item

    def list_archive(self, limit: int = 25) -> dict:
        lim = max(1, min(80, int(limit or 25)))
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT match_key, played_at, character, display_name, user_color, elo,
                          opening_name, result, winner, reason_zh, plies, accuracy, mistakes_json,
                          forked_from, source_ply, time_control, custom_elo, costume
                   FROM match_history ORDER BY rowid DESC LIMIT ?""",
                (lim,),
            ).fetchall()
        matches = []
        mistakes = []
        for r in rows:
            d = dict(r)
            try:
                m_list = json.loads(d.pop("mistakes_json", "[]") or "[]")
            except ValueError:
                m_list = []
            d["mistake_count"] = len(m_list)
            d["solved_count"] = sum(1 for x in m_list if isinstance(x, dict) and x.get("solved"))
            matches.append(d)
            for m in m_list:
                if len(mistakes) < 40:
                    mistakes.append({
                        **m,
                        "solved": bool(m.get("solved")),
                        "match_key": d["match_key"],
                        "character": d["character"],
                        "display_name": d["display_name"],
                        "user_color": d["user_color"],
                        "elo": d["elo"],
                        "opening_name": d["opening_name"],
                        "played_at": d["played_at"],
                    })
        return {"matches": matches, "mistakes": mistakes}

    def next_unsolved_mistake(
        self, *, exclude_match_key: str = "", exclude_ply: int = -1
    ) -> tuple[dict | None, int]:
        archive = self.list_archive(limit=80)
        unsolved = [m for m in archive["mistakes"] if not m.get("solved")]
        total_unsolved = len(unsolved)
        if not unsolved:
            return None, 0
        for item in unsolved:
            if not (item["match_key"] == str(exclude_match_key) and int(item.get("ply", -1)) == int(exclude_ply)):
                return item, total_unsolved
        return unsolved[0], total_unsolved

    def save_wardrobe_pref(self, character: str, costume: str, random_costume: bool) -> None:
        char_id = str(character or "").strip()
        if not char_id:
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT OR REPLACE INTO wardrobe_prefs (character, costume, random_costume)
                   VALUES (?, ?, ?)""",
                (char_id, str(costume or ""), 1 if random_costume else 0),
            )

    def get_wardrobe_prefs(self) -> dict[str, dict]:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT character, costume, random_costume FROM wardrobe_prefs").fetchall()
        return {
            str(r["character"]): {
                "costume": str(r["costume"] or ""),
                "random_costume": bool(r["random_costume"]),
            }
            for r in rows
        }

    @staticmethod
    def _summarize_character_rows(rows: list[dict], rel: dict) -> dict:
        wins = draws = losses = 0
        streak = 0
        streak_locked = False
        best_acc: float | None = None
        openings: Counter[str] = Counter()
        last_match: dict | None = None

        for r in rows:
            winner = str(r.get("winner") or "")
            res = str(r.get("result") or "*")
            # Parked/unfinished games ("中途对局") stay visible in the history
            # archive but must not skew win rates, best accuracy or last_match.
            if winner not in ("white", "black", "draw") and res not in ("1-0", "0-1", "1/2-1/2"):
                continue
            acc = r.get("accuracy")
            if acc is not None:
                val = round(float(acc), 1)
                best_acc = val if best_acc is None else max(best_acc, val)
            op = str(r.get("opening_name") or "").strip()
            if op and not op.startswith("---"):
                openings[op] += 1

            u_col = str(r.get("user_color") or "white")
            if winner == "draw" or res == "1/2-1/2":
                outcome = "draw"
                draws += 1
                streak_locked = True
            elif winner == u_col or (not winner and ((res == "1-0" and u_col == "white") or (res == "0-1" and u_col == "black"))):
                outcome = "user_win"
                wins += 1
                if not streak_locked:
                    if streak >= 0:
                        streak += 1
                    else:
                        streak_locked = True
            else:
                outcome = "ai_win"
                losses += 1
                if not streak_locked:
                    if streak <= 0:
                        streak -= 1
                    else:
                        streak_locked = True

            if last_match is None:
                last_match = {
                    "played_at": str(r.get("played_at") or ""),
                    "outcome": outcome,
                    "reason_zh": str(r.get("reason_zh") or ""),
                    "opening_name": op or "标准开局",
                    "accuracy": round(float(acc), 1) if acc is not None else None,
                    "plies": int(r.get("plies") or 0),
                }

        fav_opening = ""
        if openings:
            non_std = [(k, v) for k, v in openings.items() if k != "A00 标准开局"]
            pool = non_std if non_std else list(openings.items())
            fav_opening = max(pool, key=lambda kv: kv[1])[0]

        return {
            "games": wins + draws + losses,
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "streak": streak,
            "best_accuracy": best_acc,
            "favorite_opening": fav_opening,
            "last_match": last_match,
            "affection": rel.get("affection", 50),
            "affection_label": rel.get("affection_label", "普通"),
            "trust": rel.get("trust", 50),
            "familiarity": rel.get("familiarity", 20),
        }

    def character_memory(self, player: str, character: str, *, exclude_match_key: str = "") -> dict:
        rel = self.snapshot(player, character)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT match_key, played_at, user_color, opening_name, result, winner, reason_zh, plies, accuracy
                   FROM match_history WHERE character=? AND match_key!=? ORDER BY rowid DESC""",
                (str(character), str(exclude_match_key or "")),
            ).fetchall()
        return self._summarize_character_rows([dict(r) for r in rows], rel)

    def all_character_summaries(self, player: str) -> dict[str, dict]:
        prefs = self.get_wardrobe_prefs()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rel_rows = db.execute(
                "SELECT character, affection, trust, familiarity, mood FROM relationships WHERE player=?",
                (str(player or ""),),
            ).fetchall()
            match_rows = db.execute(
                """SELECT character, played_at, user_color, opening_name, result, winner, reason_zh, plies, accuracy
                   FROM match_history ORDER BY rowid DESC"""
            ).fetchall()
        rels: dict[str, dict] = {}
        for r in rel_rows:
            d = dict(r)
            d["affection_label"] = affection_label(d["affection"])
            rels[str(d["character"])] = d
        grouped: dict[str, list[dict]] = {}
        for r in match_rows:
            d = dict(r)
            grouped.setdefault(str(d["character"]), []).append(d)

        keys = set(rels) | set(grouped) | set(prefs)
        out: dict[str, dict] = {}
        default_rel = {"affection": 50, "affection_label": "普通", "trust": 50, "familiarity": 20}
        for k in keys:
            summary = self._summarize_character_rows(grouped.get(k, []), rels.get(k, default_rel))
            if k in prefs:
                summary["wardrobe"] = prefs[k]
            out[k] = summary
        return out
