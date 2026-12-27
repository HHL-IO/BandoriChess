"""Read-only data inspection: current game, characters, archive and runtime."""
from __future__ import annotations

from datetime import datetime
import time
from tkinter import Canvas, Frame, Label, ttk

from client import theme
from client.ui.pages import Page
from client.ui.widgets import (Button, Card, CardHeader, Field, Segmented,
                               ScrollableFrame, confirm, error, notify)


_CACHE_TTL = 6.0  # seconds a fetched tab may be reused when switching sub-pages

_TIME_CONTROL_LABELS = {
    "rapid_10_0": "10 分钟",
    "rapid_15_10": "15 分钟 + 10 秒",
    "blitz_5_0": "5 分钟",
    "blitz_3_2": "3 分钟 + 2 秒",
    "bullet_1_0": "1 分钟",
    "unlimited": "不限时",
}


def _fmt_bytes(value) -> str:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KiB"
    return f"{n / (1024 * 1024):.2f} MiB"


def _fmt_time(value) -> str:
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return "—"


def _fmt_played(value) -> str:
    text = str(value or "")
    return text if "-" in text else _fmt_time(value)


def _fmt_clocks(clocks, time_control) -> str:
    """Human-readable clocks: only real state values, never a raw dict repr."""
    if isinstance(clocks, dict) and ("white" in clocks or "black" in clocks):
        try:
            w = max(0, int(float(clocks.get("white", 0))))
            b = max(0, int(float(clocks.get("black", 0))))
        except (TypeError, ValueError):
            w = b = 0
        return f"白 {w // 60:02d}:{w % 60:02d} · 黑 {b // 60:02d}:{b % 60:02d}"
    return _TIME_CONTROL_LABELS.get(str(time_control or ""), str(time_control or "不限时"))


def _recent_moves(state: dict) -> str:
    moves = state.get("moves") or []
    tail = moves[-6:]
    if not tail:
        return "尚未落子"
    return " ".join(str(m.get("san") or "") for m in tail if m.get("san")) or "尚未落子"


class StatTile(Frame):
    """Rounded metric tile with small label and prominent value."""

    def __init__(self, master, label: str, value: str = "—", *, height: int = 66):
        super().__init__(master, bg=theme.BG, bd=0, highlightthickness=0)
        self.configure(height=theme.s(height))
        self.pack_propagate(False)
        self._height = height
        self.canvas = Canvas(self, width=1, height=1, bg=theme.BG,
                             highlightthickness=0, bd=0)
        self.canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.box = Frame(self, bg=theme.SURFACE_2, bd=0, highlightthickness=0)
        self.box.pack(fill="both", expand=True, padx=theme.s(11), pady=theme.s(9))
        Label(self.box, text=label, bg=theme.SURFACE_2, fg=theme.MUTED,
              font=theme.font(9), anchor="w").pack(anchor="w")
        self.value = Label(self.box, text=value, bg=theme.SURFACE_2, fg=theme.TEXT,
                           font=theme.font(10, True), anchor="w", justify="left",
                           wraplength=240)
        self.value.pack(anchor="w", pady=(3, 0))
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None) -> None:
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        self.canvas.delete("all")
        from client.ui.widgets import _rounded
        _rounded(self.canvas, 1, 1, w - 2, h - 2, theme.s(11),
                 fill=theme.SURFACE_2, outline=theme.LINE_SOFT, width=1)
        self.value.configure(wraplength=max(80, w - theme.s(24)))

    def set(self, value) -> None:
        self.value.configure(text=str(value if value not in (None, "") else "—"))


def _make_tree(master, columns: list[tuple[str, str, int]], height: int = 10):
    frame = Frame(master, bg=theme.SURFACE_2, bd=0, highlightthickness=1,
                  highlightbackground=theme.LINE_SOFT)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    tree = ttk.Treeview(frame, columns=[c for c, _, _ in columns],
                        show="headings", height=height, selectmode="browse")
    for key, heading, width in columns:
        tree.heading(key, text=heading)
        tree.column(key, width=theme.s(width), anchor="w", stretch=(width > 80))
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    hscroll = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scroll.set, xscrollcommand=hscroll.set)
    tree.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    hscroll.grid(row=1, column=0, sticky="ew")
    return frame, tree


class DataPage(Page):
    title = "数据检查"

    GAME_FIELDS = (
        ("character", "棋手"), ("costume", "服装"), ("elo", "等级 Elo"),
        ("color", "执色"), ("turn", "轮到"), ("plies", "步数"),
        ("opening", "开局"), ("eval", "局面评估"), ("clocks", "棋钟"),
        ("mood", "棋局情绪"), ("outcome", "对局结果"), ("pgn", "最近着法"),
    )

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        self._active_subtab = "game"
        self._available = False
        self._cache: dict[str, dict] = {}
        self._cache_at: dict[str, float] = {}
        self._characters: list[dict] = []
        self._archive: dict = {}
        self._mistake_map: dict[str, dict] = {}

        bar = Frame(self, bg=theme.BG, bd=0)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        Label(bar, text="只读查看服务数据，不改动棋局与关系存档", bg=theme.BG,
              fg=theme.MUTED, font=theme.font(9), anchor="w"
              ).pack(side="left")
        self.btn_refresh = Button(bar, "刷新数据", variant="primary", height=30,
                                  command=lambda: self.reload(force=True))
        self.btn_refresh.pack(side="right")

        self.segment = Segmented(self, [
            ("game", "当前对局"), ("characters", "棋手与关系"),
            ("archive", "历史与错题"), ("runtime", "资源与缓存"),
        ], self._show_tab)
        self.segment.grid(row=1, column=0, sticky="w", pady=(0, 10))

        scroll = ScrollableFrame(self)
        scroll.grid(row=2, column=0, sticky="nsew")
        card = Card(scroll.body, pad=18)
        card.pack(fill="x", padx=(0, 2), pady=(0, 2))
        self.rowconfigure(2, weight=1)
        self.tabs = card.body
        self.tabs.rowconfigure(0, weight=1)
        self.tabs.columnconfigure(0, weight=1)
        self._tab_frames: dict[str, Frame] = {}
        self._build_game_tab()
        self._build_characters_tab()
        self._build_archive_tab()
        self._build_runtime_tab()
        self._show_tab("game")
        scroll.bind_wheel_to_children()

    def _make_tab(self, key: str) -> Frame:
        tab = Frame(self.tabs, bg=theme.SURFACE, bd=0, highlightthickness=0)
        tab.grid(row=0, column=0, sticky="nsew")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self._tab_frames[key] = tab
        return tab

    def _show_tab(self, key: str) -> None:
        self._active_subtab = key
        for k, frame in self._tab_frames.items():
            if k == key:
                frame.tkraise()
        self.reload()

    def _build_game_tab(self):
        tab = self._make_tab("game")
        grid = Frame(tab, bg=theme.SURFACE, bd=0)
        grid.grid(row=0, column=0, sticky="nsew", padx=18, pady=16)
        for i in range(4):
            grid.columnconfigure(i, weight=1, uniform="tiles")
        self.game_labels = {}
        for idx, (key, label) in enumerate(self.GAME_FIELDS):
            tile = StatTile(grid, label)
            tile.grid(row=idx // 4, column=idx % 4, sticky="ew", padx=(0, 10), pady=(0, 10))
            self.game_labels[key] = tile.value

    def _build_characters_tab(self):
        tab = self._make_tab("characters")
        bar = Frame(tab, bg=theme.SURFACE, bd=0)
        bar.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 10))
        filter_field = Field(bar, "按棋手 / 乐队 / 棋风筛选", width=30)
        filter_field.pack(side="left", padx=(0, 14))
        self.char_filter = filter_field.var
        self.char_filter.trace_add("write", lambda *_: self._fill_characters())
        Label(bar, text="按交手胜场排序", bg=theme.SURFACE, fg=theme.MUTED,
              font=theme.font(9), anchor="w").pack(side="left")
        frame, self.char_tree = _make_tree(tab, [
            ("name", "棋手", 110), ("band", "乐队", 110), ("elo", "Elo", 60),
            ("style", "棋风", 130), ("wins", "胜", 48), ("draws", "和", 48),
            ("losses", "负", 48), ("affection", "好感", 55), ("trust", "信任", 55),
            ("familiarity", "熟悉", 55), ("opening", "常下开局", 170),
        ], height=12)
        frame.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 16))

    def _build_archive_tab(self):
        tab = self._make_tab("archive")
        tab.rowconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        m_frame, self.match_tree = _make_tree(tab, [
            ("played_at", "时间", 110), ("character", "棋手", 100),
            ("color", "执色", 55), ("result", "结果", 80), ("plies", "步数", 55),
            ("accuracy", "准确度", 70), ("opening", "开局", 150),
            ("mistakes", "错题/攻克", 85),
        ], height=7)
        m_frame.grid(row=0, column=0, sticky="nsew", padx=18, pady=(14, 6))
        e_frame, self.mistake_tree = _make_tree(tab, [
            ("played_at", "时间", 110), ("character", "棋手", 100),
            ("ply", "手数", 55), ("label", "类型", 90), ("san", "实战", 80),
            ("best", "引擎首选", 90), ("solved", "已攻克", 65),
        ], height=7)
        e_frame.grid(row=1, column=0, sticky="nsew", padx=18, pady=(6, 6))
        self.mistake_tree.bind("<<TreeviewSelect>>", self._mistake_selected)
        self.mistake_detail = Label(
            tab, text="点选一条错题查看详情。", bg=theme.SURFACE, fg=theme.MUTED,
            font=theme.font(9), anchor="w", justify="left",
        )
        self.mistake_detail.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 12))

    def _build_runtime_tab(self):
        tab = self._make_tab("runtime")
        grid = Frame(tab, bg=theme.SURFACE, bd=0)
        grid.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 10))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        self.runtime_labels = {}
        keys = (
            ("engine", "引擎"), ("characters", "棋手数"), ("outfits", "服装数"),
            ("local_voice", "本地 TTS 权重"), ("db", "关系库大小"),
            ("snapshot", "续盘快照"), ("tts_cache", "语音缓存合计"),
            ("cloud_cache", "云端缓存 (.bin)"), ("local_cache", "本地缓存 (.wav)"),
        )
        for idx, (key, label) in enumerate(keys):
            tile = StatTile(grid, label, height=62)
            tile.grid(row=idx // 2, column=idx % 2, sticky="ew",
                      padx=(0, 10), pady=(0, 10))
            self.runtime_labels[key] = tile.value
        self.btn_prune = Button(tab, "按当前策略清理语音缓存", variant="secondary",
                                state="disabled", command=self._prune_cache)
        self.btn_prune.grid(row=1, column=0, sticky="w", padx=18, pady=(4, 16))

    # ── Data loading ───────────────────────────────────────────────────────
    def reload(self, force: bool = False) -> None:
        """Fetch only the active sub-page; reuse a just-fetched tab briefly."""
        available = self.app.service.status in ("running", "external")
        self._set_available(available)
        if not available:
            return
        tab = self._active_subtab
        if not force and self._cache_fresh(tab):
            self._apply_tab(tab)
            return
        api = self.app.api

        def work():
            if tab == "game":
                return api.get_state()
            if tab == "characters":
                return api.get_characters()
            if tab == "archive":
                return api.get_archive()
            if tab == "runtime":
                return api.get_diagnostics()
            return {}

        def failed(exc):
            if self.app.service.status in ("running", "external") and self.app.api is api:
                error(self, str(exc))

        self.app.run_async(
            work,
            on_done=lambda data, t=tab: self._on_loaded(t, data, api),
            on_error=failed,
            key=f"data:{tab}:{api.base_url}", coalesce=True,
        )

    def _on_loaded(self, tab: str, data: dict, api=None) -> None:
        if api is not None and self.app.api is not api:
            return  # a stale response from a previous address/service
        self._cache[tab] = data if isinstance(data, dict) else {}
        self._cache_at[tab] = time.monotonic()
        if tab == self._active_subtab and self._available:
            self._apply_tab(tab)

    def _cache_fresh(self, tab: str) -> bool:
        return tab in self._cache and (time.monotonic() - self._cache_at.get(tab, 0.0)) < _CACHE_TTL

    def _apply_tab(self, tab: str) -> None:
        data = self._cache.get(tab) or {}
        if tab == "game":
            self._apply_game(data.get("state", {}) or {})
        elif tab == "characters":
            self._characters = data.get("characters", []) or []
            self._fill_characters()
        elif tab == "archive":
            self._fill_archive(data)
        elif tab == "runtime":
            self._apply_runtime(data)

    def _set_available(self, available: bool) -> None:
        self._available = available
        state = "normal" if available else "disabled"
        self.btn_refresh.configure(state=state)
        self.btn_prune.configure(state=state)
        if not available:
            self._cache.clear()
            self._cache_at.clear()
            self._show_unavailable()

    def _show_unavailable(self) -> None:
        for label in self.game_labels.values():
            label.configure(text="服务未运行")
        self._characters = []
        self._fill_characters()
        self._archive = {}
        self._fill_archive({})
        self.mistake_detail.configure(text="服务未运行时无法读取历史与错题。")
        for label in self.runtime_labels.values():
            label.configure(text="服务未运行")

    # ── Rendering ──────────────────────────────────────────────────────────
    def _apply_game(self, st: dict) -> None:
        mood = st.get("table_mood") or {}
        outcome = st.get("outcome") or {}
        clocks = st.get("clocks")
        opening = st.get("opening") or {}
        ev = st.get("eval") or {}
        color = {"white": "白方", "black": "黑方"}.get(str(st.get("user_color")), "—")
        values = {
            "character": st.get("persona", {}).get("display_name") or st.get("character"),
            "costume": st.get("costume_name") or st.get("costume"),
            "elo": st.get("effective_elo"),
            "color": color,
            "turn": "白方" if st.get("turn") == "white" else ("黑方" if st.get("turn") == "black" else "—"),
            "plies": len(st.get("moves") or []),
            "opening": f"{opening.get('eco', '')} {opening.get('name_zh', '')}".strip() or "—",
            "eval": (f"{ev.get('eval_text', '0.00')}（白方胜率 {ev.get('white_win_pct', 50)}%）"
                     if ev else "—"),
            "clocks": _fmt_clocks(clocks, st.get("time_control")),
            "mood": f"{mood.get('label') or '平静'} / 待机 {mood.get('rest') or '—'}",
            "outcome": outcome.get("reason_zh") if outcome.get("over") else "进行中",
            "pgn": _recent_moves(st),
        }
        for key, value in values.items():
            self.game_labels[key].configure(text=str(value if value not in (None, "") else "—"))

    def _fill_characters(self):
        if not hasattr(self, "char_tree"):
            return
        for item in self.char_tree.get_children():
            self.char_tree.delete(item)
        needle = self.char_filter.get().strip().lower()
        rows = []
        for c in self._characters:
            hay = " ".join(str(c.get(k) or "") for k in ("display_name", "character",
                                                         "band_name", "style_title")).lower()
            if needle and needle not in hay:
                continue
            rec = c.get("record") or {}
            rows.append((
                -(int(rec.get("wins") or 0)),
                (str(c.get("display_name") or c.get("character")),
                 str(c.get("band_name") or ""), c.get("elo", "—"),
                 str(c.get("style_title") or ""),
                 rec.get("wins", 0), rec.get("draws", 0), rec.get("losses", 0),
                 rec.get("affection", 50), rec.get("trust", 50),
                 rec.get("familiarity", 20), str(rec.get("favorite_opening") or "—")),
            ))
        rows.sort(key=lambda x: x[0])
        for _, values in rows:
            self.char_tree.insert("", "end", values=values)

    def _fill_archive(self, archive: dict) -> None:
        for tree in (self.match_tree, self.mistake_tree):
            for item in tree.get_children():
                tree.delete(item)
        self._mistake_map.clear()
        for m in archive.get("matches", []) or []:
            self.match_tree.insert("", "end", values=(
                _fmt_played(m.get("played_at")), m.get("display_name") or m.get("character"),
                {"white": "白方", "black": "黑方"}.get(str(m.get("user_color")), m.get("user_color")),
                m.get("result"), m.get("plies"),
                m.get("accuracy"), m.get("opening_name"),
                f"{m.get('mistake_count', 0)} / {m.get('solved_count', 0)}",
            ))
        for idx, m in enumerate(archive.get("mistakes", []) or []):
            iid = f"m{idx}"
            self._mistake_map[iid] = m
            self.mistake_tree.insert("", "end", iid=iid, values=(
                _fmt_played(m.get("played_at")), m.get("display_name") or m.get("character"),
                m.get("ply"), m.get("label_zh") or m.get("classification"),
                m.get("san"), m.get("best_move_san"),
                "是" if m.get("solved") else "否",
            ))
        self.mistake_detail.configure(text="点选一条错题查看详情。")

    def _mistake_selected(self, _event=None) -> None:
        selection = self.mistake_tree.selection()
        m = self._mistake_map.get(selection[0]) if selection else None
        if not m:
            return
        label = m.get("label_zh") or m.get("classification") or "失误"
        status = "已攻克" if m.get("solved") else "待攻克"
        detail = (
            f"{_fmt_played(m.get('played_at'))} · {m.get('display_name') or m.get('character')} · "
            f"第 {m.get('ply')} 手【{label}】：实战 {m.get('san')}，引擎首选 {m.get('best_move_san') or '—'}"
            f"（{status}）"
        )
        self.mistake_detail.configure(text=detail)

    def _apply_runtime(self, diag: dict) -> None:
        rt = diag.get("runtime", {}) or {}
        cache = rt.get("tts_cache", {}) or {}
        snap = rt.get("snapshot", {}) or {}
        warm_state = (diag.get("voice_warmup") or {}).get("state") or "idle"
        warm_label = {
            "warming": "预热中…", "ready": "已就绪", "failed": "预热失败",
            "disabled": "未启用", "idle": "未预热",
        }.get(warm_state, warm_state)
        values = {
            "engine": f"{diag.get('engine', '—')}（{'Stockfish' if diag.get('has_stockfish') else '内置引擎'}）",
            "characters": diag.get("characters", "—"),
            "outfits": diag.get("outfits", "—"),
            "local_voice": f"{'已安装' if diag.get('local_installed') else '未安装'} · {warm_label}",
            "db": _fmt_bytes(rt.get("chess_db_bytes")),
            "snapshot": (f"{_fmt_bytes(snap.get('bytes'))} · {_fmt_time(snap.get('mtime'))}"
                         if snap.get("exists") else "尚无快照"),
            "tts_cache": f"{cache.get('files', 0)} 个 · {_fmt_bytes(cache.get('bytes'))}",
            "cloud_cache": f"{cache.get('cloud', {}).get('files', 0)} 个 · {_fmt_bytes(cache.get('cloud', {}).get('bytes'))}",
            "local_cache": f"{cache.get('local', {}).get('files', 0)} 个 · {_fmt_bytes(cache.get('local', {}).get('bytes'))}",
        }
        for key, value in values.items():
            self.runtime_labels[key].configure(text=str(value))

    def _prune_cache(self) -> None:
        if not self._available:
            return
        if not confirm(self, "按当前保留策略删除过期或超量的语音缓存文件？\n（仅清理 .runtime/tts_cache 下的 .bin / .wav）"):
            return

        def done(diag):
            if isinstance(diag, dict):
                self._cache["runtime"] = diag
                self._cache_at["runtime"] = time.monotonic()
                if self._active_subtab == "runtime":
                    self._apply_runtime(diag)
            notify(self, "语音缓存清理完成")

        self.app.run_async(self.app.api.prune_tts_cache, on_done=done,
                           on_error=lambda exc: error(self, str(exc)),
                           key="data:prune", coalesce=True)

    def on_activate(self) -> None:
        self.reload(force=True)

    def on_service_change(self) -> None:
        available = self.app.service.status in ("running", "external")
        self._set_available(available)
        if available:
            self.reload(force=True)
