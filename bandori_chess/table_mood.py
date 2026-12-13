"""Short-lived, chess-specific reactions. No engine calls or relationship writes."""
from dataclasses import dataclass

from .personas import ChessPersona


@dataclass(frozen=True)
class TableMood:
    label: str = ""
    rest: str = ""
    strength: int = 0  # 3 = fresh; lose one step per uneventful turn
    direction: str = ""
    notice: str = ""  # reaction to the player's move, before revealing the reply
    reply: str = ""   # gesture as the chess opponent moves
    event: str = ""

    def public(self) -> dict:
        return dict(label=self.label, rest=self.rest, strength=self.strength,
                    notice=self.notice, reply=self.reply)

    def prompt(self) -> str:
        if not self.strength:
            return ""
        return (f"【本局情绪】{self.label}。{self.direction} "
                "只影响这局的语气和动作，不要念出提示，不必每次重提原因。")


def result_mood(outcome: dict, user_side: str) -> TableMood:
    if outcome["winner"] == "draw":
        return TableMood("释然", "smile", 2, "双方和棋，放松下来。", reply="smile", event="draw")
    if outcome["winner"] == user_side:
        return TableMood("遗憾", "sad", 2, "你输了，有点不甘心，也欣赏对手。", reply="sad", event="lost")
    return TableMood("欣喜", "smile", 3, "你赢了，开心但照顾对手的感受。", reply="smile", event="won")


def _ai_odds(move: dict) -> float:
    return move["white_win_pct"] if move["mover"] == "white" else 100 - move["white_win_pct"]


def turn_mood(persona: ChessPersona, previous: TableMood, user: dict, ai: dict,
              previous_user: dict | None, previous_ai: dict | None, turn: int) -> TableMood:
    """Choose a beat once, not on every state read or later engine reanalysis."""
    bold = (persona.aggression + persona.risk_appetite) / 2 >= .68
    reserved = persona.positional_weight >= .75 or persona.aggression < .4
    mistakes = {"mistake", "blunder", "miss"}
    cls = user["classification"]
    win = _ai_odds(ai)
    before = _ai_odds(previous_ai) if previous_ai else 50
    check = user["gives_check"]
    repeated_check = previous_user and previous_user["gives_check"]
    notice = ("serious" if reserved or repeated_check else "surprised") if check else ""

    if cls in ("brilliant", "great"):
        return TableMood("赞叹", "smile", 3, "对方刚走出好棋，欣赏之余认真应对。",
                         "question" if reserved else "surprised", "smile" if bold else "nod", "admire")
    if cls in mistakes and previous_user and previous_user["classification"] in mistakes:
        return TableMood("关切", "smile", 2, "对手接连失误，给一点具体鼓励，别挖苦或炫耀。",
                         notice, "nod", "encourage")
    if ai["classification"] in mistakes or win <= 30 < before:
        return TableMood("凝神" if bold else "紧张", "serious", 3,
                         "你的应对有压力，想找反击机会。" if bold else "感到压力，先稳住阵脚。",
                         notice, "thinking" if bold else "serious", "pressure")
    if ai["gives_check"]:
        return TableMood("振奋" if bold else "专注", "smile" if bold else "serious", 2,
                         "你刚将军，留意对方怎么化解。", notice,
                         "kime" if bold and previous.event != "attack" else "nod", "attack")
    if check:
        return TableMood("迎战" if bold else "警觉", "serious", 2,
                         "刚刚化解了对方的将军，还在留意后续攻势。", notice,
                         "kime" if bold else "thinking", "checked")
    if win >= 70 > before:
        return TableMood("自信" if bold else "从容", "smile", 3,
                         "优势在你这边，保持耐心，别提前庆祝。", "",
                         "kime" if bold else "smile", "ahead")

    # No new dramatic beat. Keep a softer resting expression, not another big gesture.
    reply = "nod" if turn % 3 == 1 else ""
    if ai["is_capture"]:
        reply = "kime" if bold and not user["is_capture"] else "serious"
    reversed_advantage = ((previous.event == "ahead" and win < 57)
                          or (previous.event == "pressure" and win > 52))
    if previous.strength > 1 and not reversed_advantage:
        return TableMood(previous.label, previous.rest, previous.strength - 1,
                         "前几手的情绪还没完全散去，语气逐渐平复，以当前盘面为准。",
                         reply=reply, event=previous.event)
    return TableMood(reply=reply)
