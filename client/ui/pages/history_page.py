"""History archive page: browse past games, preview positions, fork or review.

Read-only by design: the console never renders an interactive board.  It shows a
small static preview, lets the user step through the moves, and hands actual
play / review over to the WebView2 game window after the backend has prepared
the new branch or loaded the archived game.
"""
from __future__ import annotations

from tkinter import Canvas, Frame, Label, Listbox, ttk

from client import theme
from client.board_preview import (
    board_rows, last_move_squares, move_number_label, parse_fen_board,
    piece_glyph, result_label,
)
from client.ui.pages import Page
from client.ui.widgets import (
    Button, Card, Choice, Field, PageHeader, ScrollableFrame, SlimScrollbar,
    confirm, error, notify, save_unfinished_dialog,
)


def _needs_unfinished_save(state: dict) -> bool:
    """True for a normal, unfinished live game with at least one move made."""
    return bool(
        isinstance(state, dict)
        and (state.get("moves") or [])
        and not (state.get("outcome") or {}).get("over")
        and not state.get("drill")
        and not state.get("archive_view")
    )


class BoardPreview(Canvas):
    """Small read-only board; no clicks, no drag, just FEN + last-move highlight."""

    LIGHT = "#e9dcc3"
    DARK = "#8a6a4d"

    def __init__(self, master, size: int = 176):
        side = theme.s(size)
        super().__init__(master, width=side, height=side, bg=theme.SURFACE_2,
                         highlightthickness=1, highlightbackground=theme.LINE,
                         bd=0, takefocus=0)
        self._board: dict[str, str] = {}
        self._last_move: tuple[str, str] | None = None
        self.bind("<Configure>", lambda _e: self._draw())

    def set_position(self, fen: str, last_move: tuple[str, str] | None = None) -> None:
        try:
            self._board = parse_fen_board(fen)
        except ValueError:
            self._board = {}
        self._last_move = last_move
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        side = float(min(w, h))
        cell = side / 8.0
        x0 = (w - side) / 2.0
        y0 = (h - side) / 2.0
        grid = board_rows(self._board)
        for row in range(8):
            for col in range(8):
                x1 = x0 + col * cell
                y1 = y0 + row * cell
                fill = self.LIGHT if (row + col) % 2 == 0 else self.DARK
                self.create_rectangle(x1, y1, x1 + cell, y1 + cell, fill=fill, outline="")
        if self._last_move:
            for square in self._last_move:
                if len(square) == 2 and square[0] in "abcdefgh" and square[1] in "12345678":
                    col = "abcdefgh".index(square[0])
                    row = 8 - int(square[1])
                    x1 = x0 + col * cell
                    y1 = y0 + row * cell
                    self.create_rectangle(x1 + 1.5, y1 + 1.5, x1 + cell - 1.5,
                                          y1 + cell - 1.5, outline=theme.ACCENT, width=2)
        font = ("Segoe UI Symbol", -max(8, int(cell * 0.66)))
        for row in range(8):
            for col in range(8):
                code = grid[row][col]
                if not code:
                    continue
                glyph = piece_glyph(code)
                if not glyph:
                    continue
                cx = x0 + (col + 0.5) * cell
                cy = y0 + (row + 0.5) * cell
                if code.startswith("w"):
                    # A dark halo keeps the white glyphs legible on light squares.
                    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
                        self.create_text(cx + dx, cy + dy, text=glyph,
                                         fill="#2a2018", font=font)
                    self.create_text(cx, cy, text=glyph, fill="#fbf7ec", font=font)
                else:
                    self.create_text(cx, cy, text=glyph, fill="#171920", font=font)


class HistoryPage(Page):
    title = "棋局记录"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self._available = False
        self._matches: list[dict] = []
        self._match_map: dict[str, tuple[dict, str, str]] = {}
        self._detail_cache: dict[str, dict] = {}
        self._detail: dict | None = None
        self._selected_key = ""
        self._loading_key = ""
        self._preview_ply = 0
        self._detail_gen = 0
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        scroll = ScrollableFrame(self)
        scroll.grid(row=0, column=0, sticky="nsew")
        content = scroll.body
        content.columnconfigure(0, weight=1)
        content.rowconfigure(1, weight=1)
        self._scroll = scroll

        def header_actions(parent, bg):
            bar = Frame(parent, bg=bg, bd=0)
            Button(bar, "刷新", variant="ghost", height=28, size=9, padx=10,
                   command=lambda: self.reload(force=True)).pack(
                       side="left", padx=(0, theme.s(4)))
            Button(bar, "保存当前为中途对局", variant="secondary", height=28, size=9,
                   padx=12, command=self._save_current).pack(
                       side="left", padx=(0, theme.s(4)))
            Button(bar, "继续当前对局", variant="ghost", height=28, size=9, padx=10,
                   command=self._continue_current).pack(side="left")
            return bar

        PageHeader(content, "棋局记录",
                   "回看每一局，从任意一手重新开始；实际对弈在独立窗口中完成。",
                   right=header_actions).grid(row=0, column=0, sticky="ew",
                                              pady=(0, theme.s(8)))

        # ── Match list ─────────────────────────────────────────────────────
        list_card = Card(content, pad=10)
        list_card.grid(row=1, column=0, sticky="nsew", pady=(0, theme.s(8)))
        lb = list_card.body
        filters = Frame(lb, bg=theme.SURFACE, bd=0)
        filters.pack(fill="x", pady=(0, theme.s(6)))
        search = Field(filters, "搜索（对手 / 开局 / 日期）", width=20)
        search.pack(side="left", padx=(0, theme.s(10)))
        self._search_var = search.var
        self._search_var.trace_add("write", lambda *_: self._fill_matches(keep_selection=True))
        self.result_filter = Choice(
            filters, "结果",
            [("全部结果", "all"), ("胜利", "win"), ("和棋", "draw"),
             ("惜败", "loss"), ("未完成", "unfinished")],
            current="all",
            on_change=lambda _value: self._fill_matches(keep_selection=True), width=11,
        )
        self.result_filter.pack(side="left", padx=(0, theme.s(10)))
        self.count_label = Label(filters, text="", bg=theme.SURFACE, fg=theme.MUTED,
                                 font=theme.font(9), anchor="e")
        self.count_label.pack(side="right")

        self.empty_label = Label(lb, text="", bg=theme.SURFACE, fg=theme.MUTED,
                                 font=theme.font(9), anchor="w", justify="left")
        self.empty_label.pack(side="bottom", fill="x", pady=(theme.s(5), 0))
        tree_frame = Frame(lb, bg=theme.SURFACE, bd=0, highlightthickness=0)
        tree_frame.pack(fill="both", expand=True)
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            tree_frame,
            columns=("played", "opponent", "result", "accuracy", "plies", "opening", "tag"),
            show="headings", height=3, selectmode="browse",
        )
        for key, heading, width in (
            ("played", "时间", 106), ("opponent", "对手", 82), ("result", "结果", 52),
            ("accuracy", "准确度", 60), ("plies", "步数", 44), ("opening", "开局", 150),
            ("tag", "标记", 62),
        ):
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=theme.s(width), anchor="w",
                             stretch=(key == "opening"))
        yscroll = SlimScrollbar(tree_frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns", padx=(theme.s(2), 0))
        self.tree.bind("<<TreeviewSelect>>", self._on_select_match)

        # ── Selected match detail ─────────────────────────────────────────
        detail_card = Card(content, pad=10)
        detail_card.grid(row=2, column=0, sticky="ew")
        db = detail_card.body
        self.detail_title = Label(db, text="选择一局开始回顾", bg=theme.SURFACE,
                                  fg=theme.TEXT, font=theme.font(11, True), anchor="w")
        self.detail_title.pack(fill="x")
        self.detail_meta = Label(db, text="", bg=theme.SURFACE, fg=theme.MUTED,
                                 font=theme.font(9), anchor="w", justify="left",
                                 wraplength=theme.s(680))
        self.detail_meta.pack(fill="x", pady=(theme.s(1), theme.s(6)))
        body_row = Frame(db, bg=theme.SURFACE, bd=0)
        body_row.pack(fill="x")

        left = Frame(body_row, bg=theme.SURFACE, bd=0)
        left.pack(side="left", anchor="n")
        self.board = BoardPreview(left, size=148)
        self.board.pack()
        nav = Frame(left, bg=theme.SURFACE, bd=0)
        nav.pack(fill="x", pady=(theme.s(6), 0))
        Button(nav, "⏮", variant="ghost", height=26, size=9, min_width=24, padx=3,
               command=lambda: self._step_to(0)).pack(side="left")
        Button(nav, "◀", variant="ghost", height=26, size=9, min_width=24, padx=3,
               command=lambda: self._step_by(-1)).pack(side="left", padx=(theme.s(2), 0))
        self.ply_label = Label(nav, text="0 / 0", bg=theme.SURFACE, fg=theme.TEXT_SOFT,
                               font=theme.font(9, mono=True))
        self.ply_label.pack(side="left", padx=(theme.s(4), 0))
        Button(nav, "▶", variant="ghost", height=26, size=9, min_width=24, padx=3,
               command=lambda: self._step_by(1)).pack(side="left", padx=(theme.s(4), 0))
        Button(nav, "⏭", variant="ghost", height=26, size=9, min_width=24, padx=3,
               command=lambda: self._step_to(9999)).pack(side="left", padx=(theme.s(2), 0))

        right = Frame(body_row, bg=theme.SURFACE, bd=0)
        right.pack(side="left", fill="both", expand=True, padx=(theme.s(12), 0))
        move_wrap = Frame(right, bg=theme.SURFACE_2, bd=0, highlightthickness=1,
                          highlightbackground=theme.LINE_SOFT)
        move_wrap.pack(fill="both", expand=True)
        self.move_list = Listbox(
            move_wrap, height=7, bg=theme.SURFACE_2, fg=theme.TEXT_SOFT,
            selectbackground=theme.ROSE_TINT, selectforeground=theme.TEXT,
            highlightthickness=0, bd=0, font=theme.font(9, mono=True),
            activestyle="none", exportselection=False,
        )
        self.move_list.pack(side="left", fill="both", expand=True,
                            padx=theme.s(8), pady=theme.s(6))
        mscroll = SlimScrollbar(move_wrap, command=self.move_list.yview)
        self.move_list.configure(yscrollcommand=mscroll.set)
        mscroll.pack(side="right", fill="y", padx=(0, theme.s(2)))
        self.move_list.bind("<<ListboxSelect>>", self._on_move_selected)
        self.mistake_note = Label(right, text="", bg=theme.SURFACE, fg=theme.MUTED,
                                  font=theme.font(9), anchor="w", justify="left",
                                  wraplength=theme.s(360))
        self.mistake_note.pack(fill="x", pady=(theme.s(5), 0))

        actions = Frame(right, bg=theme.SURFACE, bd=0)
        actions.pack(fill="x", pady=(theme.s(6), 0))
        self.btn_continue = Button(actions, "从此处继续（新分支）", variant="primary",
                                   height=30, size=9, padx=13,
                                   command=self._continue_from_here)
        self.btn_continue.pack(side="left", padx=(0, theme.s(7)))
        self.btn_review = Button(actions, "打开复盘（对弈窗口）", variant="accent",
                                 height=30, size=9, padx=13, command=self._open_review)
        self.btn_review.pack(side="left", padx=(0, theme.s(7)))
        self.btn_copy = Button(actions, "复制 PGN", variant="ghost", height=30, size=9,
                               padx=10, command=self._copy_pgn)
        self.btn_copy.pack(side="left")

        scroll.bind_wheel_to_children()
        self._set_detail(None)
        self._update_actions()

    # ── Availability / loading ─────────────────────────────────────────────
    def reload(self, force: bool = False) -> None:
        available = self.app.service.status in ("running", "external")
        self._set_available(available)
        if not available:
            return
        if not force and self._matches:
            self._fill_matches(keep_selection=True)
            return
        if force:
            self._detail_cache.clear()
        api = self.app.api

        def done(payload):
            if api is not self.app.api:
                return
            self._matches = list((payload or {}).get("matches") or [])
            self._fill_matches(keep_selection=True)

        def failed(exc):
            if api is self.app.api and self.app.service.status in ("running", "external"):
                error(self, str(exc))

        self.app.run_async(
            lambda: api.get_archive(limit=80),
            on_done=done, on_error=failed,
            key=f"history:list:{api.base_url}", coalesce=True,
        )

    def _set_available(self, available: bool) -> None:
        self._available = available
        if not available:
            self._detail_gen += 1
            self._loading_key = ""
            self._matches = []
            self._match_map = {}
            self._detail_cache.clear()
            self._selected_key = ""
            for item in self.tree.get_children():
                self.tree.delete(item)
            self.count_label.configure(text="")
            self.empty_label.configure(text="服务未运行，启动服务后即可查看历史对局。")
            self._set_detail(None)
            self.detail_title.configure(text="服务未运行，无法读取棋局历史")
        self._update_actions()
        self._refresh_scroll()

    def _refresh_scroll(self) -> None:
        try:
            self._scroll.refresh()
        except Exception:
            pass

    def _fill_matches(self, keep_selection: bool = False) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._match_map = {}
        if not self._available:
            self.count_label.configure(text="")
            self.empty_label.configure(text="服务未运行，启动服务后即可查看历史对局。")
            return
        needle = self._search_var.get().strip().lower()
        wanted = self.result_filter.get() or "all"
        rows: list[tuple[dict, str, str]] = []
        for match in self._matches:
            label = result_label(str(match.get("result") or "*"),
                                 str(match.get("winner") or ""),
                                 str(match.get("user_color") or "white"))
            if wanted == "win" and label != "胜利":
                continue
            if wanted == "draw" and label != "和棋":
                continue
            if wanted == "loss" and label != "惜败":
                continue
            if wanted == "unfinished" and label != "未完成":
                continue
            hay = " ".join(str(match.get(k) or "") for k in (
                "display_name", "character", "opening_name", "played_at",
                "result", "reason_zh",
            )).lower()
            if needle and needle not in hay:
                continue
            tags = []
            if match.get("forked_from"):
                tags.append("分支")
            if label == "未完成":
                tags.append("中途")
            rows.append((match, label, " · ".join(tags)))

        for match, label, tag in rows:
            key = str(match.get("match_key") or "")
            if not key:
                continue
            self._match_map[key] = (match, label, tag)
            accuracy = match.get("accuracy")
            acc_text = f"{float(accuracy):.1f}%" if accuracy is not None else "—"
            self.tree.insert("", "end", iid=key, values=(
                str(match.get("played_at") or "—"),
                str(match.get("display_name") or match.get("character") or "—"),
                label, acc_text, match.get("plies", 0),
                str(match.get("opening_name") or "—"), tag or "",
            ))
        filtered = bool(needle) or wanted != "all"
        self.count_label.configure(
            text=f"共 {len(rows)} 局" + (f" / 归档 {len(self._matches)}" if filtered else ""))
        if rows:
            self.empty_label.configure(text="")
        elif self._matches:
            self.empty_label.configure(text="没有符合当前筛选条件的对局。")
        else:
            self.empty_label.configure(
                text="还没有归档的历史对局。完成对局、复盘或在「保存当前为中途对局」后会出现在这里。")

        if keep_selection and self._selected_key in self._match_map:
            self.tree.selection_set(self._selected_key)
            self.tree.see(self._selected_key)
            self._on_select_match()
        elif rows:
            first = str(rows[0][0].get("match_key") or "")
            self._selected_key = ""
            self._loading_key = ""
            self.tree.selection_set(first)
            self.tree.see(first)
            self._on_select_match()
        else:
            self._selected_key = ""
            self._loading_key = ""
            self._set_detail(None)
        self._refresh_scroll()

    # ── Detail / preview ───────────────────────────────────────────────────
    def _on_select_match(self, _event=None) -> None:
        selection = self.tree.selection()
        key = selection[0] if selection else ""
        if not key:
            return
        if key == self._selected_key and (self._detail is not None or self._loading_key == key):
            return
        self._selected_key = key
        cached = self._detail_cache.get(key)
        if cached is not None:
            self._loading_key = ""
            self._set_detail(cached)
            return
        self._loading_key = key
        self._set_detail(None)
        self.detail_title.configure(text="正在读取棋局详情…")
        self._detail_gen += 1
        generation = self._detail_gen
        api = self.app.api

        def done(payload):
            if generation != self._detail_gen or api is not self.app.api or not self._available:
                return
            detail = payload if isinstance(payload, dict) else {}
            self._detail_cache[key] = detail
            if self._selected_key == key:
                self._loading_key = ""
                self._set_detail(detail)

        def failed(exc):
            if generation == self._detail_gen and api is self.app.api:
                if self._selected_key == key:
                    self._loading_key = ""
                error(self, str(exc))

        self.app.run_async(
            lambda: api.get_archive_detail(key),
            on_done=done, on_error=failed,
            key=f"history:detail:{key}", coalesce=True,
        )

    def _set_detail(self, detail: dict | None) -> None:
        self._detail = detail
        self.move_list.delete(0, "end")
        self._preview_ply = 0
        if not detail:
            self.detail_title.configure(text="选择一局开始回顾")
            self.detail_meta.configure(text="")
            self.board.set_position("8/8/8/8/8/8/8/8 w - - 0 1")
            self.ply_label.configure(text="0 / 0")
            self.mistake_note.configure(text="")
            self._update_actions()
            self._refresh_scroll()
            return
        match = detail.get("match") or {}
        san_moves = detail.get("san_moves") or []
        label = result_label(str(match.get("result") or "*"),
                             str(match.get("winner") or ""),
                             str(match.get("user_color") or "white"))
        self.detail_title.configure(
            text=f"vs {match.get('display_name') or match.get('character') or '—'} · {label}")
        parts = [
            str(match.get("played_at") or "—"),
            str(match.get("opening_name") or "—"),
            "执白" if match.get("user_color") == "white" else "执黑",
            f"Elo {match.get('elo') or '—'}",
            f"{len(san_moves)} 手",
        ]
        if match.get("accuracy") is not None:
            try:
                parts.append(f"准确度 {float(match['accuracy']):.1f}%")
            except (TypeError, ValueError):
                pass
        if match.get("forked_from"):
            parts.append(f"分支自第 {int(match.get('source_ply') or 1)} 手")
        if detail.get("is_unfinished"):
            parts.append("未完成")
        if match.get("reason_zh"):
            parts.append(str(match["reason_zh"]))
        self.detail_meta.configure(text=" · ".join(parts))
        for index, san in enumerate(san_moves, start=1):
            try:
                text = move_number_label(index, str(san))
            except ValueError:
                text = f"{index}. {san}"
            self.move_list.insert("end", text)
        mistakes = match.get("mistakes") or []
        if mistakes:
            preview = "；".join(
                f"第 {m.get('ply')} 手 {m.get('san')}（{m.get('label_zh', '失误')}）"
                for m in mistakes[:3] if isinstance(m, dict)
            )
            more = "…" if len(mistakes) > 3 else ""
            self.mistake_note.configure(text=f"本局收录 {len(mistakes)} 道错题：{preview}{more}")
        elif detail.get("is_unfinished"):
            self.mistake_note.configure(text="中途对局：可在任意一手前开新分支继续。")
        else:
            self.mistake_note.configure(text="本局暂无收录错题。")
        self._preview_ply = len(san_moves)
        self._update_preview()
        self._refresh_scroll()

    def _update_preview(self) -> None:
        detail = self._detail
        if not detail:
            return
        fens = detail.get("fens") or []
        if not fens:
            return
        total = len(fens) - 1
        ply = max(0, min(total, int(self._preview_ply)))
        self._preview_ply = ply
        uci_moves = detail.get("uci_moves") or []
        last = last_move_squares(uci_moves[ply - 1]) if 0 < ply <= len(uci_moves) else None
        self.board.set_position(fens[ply], last)
        terminal = detail.get("terminal") or []
        suffix = " · 终局" if (terminal and ply < len(terminal) and terminal[ply]) else ""
        self.ply_label.configure(text=f"{ply} / {total}{suffix}")
        if self.move_list.size():
            self.move_list.selection_clear(0, "end")
            if ply > 0:
                self.move_list.selection_set(ply - 1)
                self.move_list.see(ply - 1)
        self._update_actions()

    def _on_move_selected(self, _event=None) -> None:
        selection = self.move_list.curselection()
        if not selection:
            return
        self._preview_ply = int(selection[0]) + 1
        self._update_preview()

    def _step_by(self, delta: int) -> None:
        if not self._detail:
            return
        self._preview_ply = int(self._preview_ply) + int(delta)
        self._update_preview()

    def _step_to(self, ply: int) -> None:
        if not self._detail:
            return
        self._preview_ply = int(ply)
        self._update_preview()

    def _update_actions(self) -> None:
        has_detail = self._detail is not None
        online = bool(self._available)
        self.btn_copy.configure(state="normal" if has_detail else "disabled")
        self.btn_review.configure(state="normal" if has_detail and online else "disabled")
        self.btn_continue.configure(state="normal" if has_detail and online else "disabled")

    # ── Actions ────────────────────────────────────────────────────────────
    def _requires_service(self) -> bool:
        if self.app.service.status in ("running", "external"):
            return True
        error(self, "服务未运行，请先启动服务")
        return False

    def _with_unfinished_guard(self, proceed) -> None:
        """Ask about an unfinished live game before replacing the session."""
        if not self._requires_service():
            return
        api = self.app.api

        def got_state(payload):
            if api is not self.app.api:
                return
            state = (payload or {}).get("state") or {}
            if _needs_unfinished_save(state):
                choice = save_unfinished_dialog(self)
                if choice == "cancel":
                    return
                proceed(choice == "save")
            else:
                proceed(False)

        def failed(exc):
            if api is self.app.api:
                error(self, str(exc))

        self.app.run_async(lambda: api.get_state(), on_done=got_state,
                           on_error=failed, key="history:state", coalesce=True)

    def _after_switch(self, message: str) -> None:
        self._set_detail(None)
        self._detail_cache.clear()
        self.app.refresh_game_window()
        notify(self, message)
        self.reload(force=True)

    def _continue_from_here(self) -> None:
        if not self._detail or not self._selected_key:
            return
        key = self._selected_key
        ply = int(self._preview_ply) + 1
        total = len(self._detail.get("san_moves") or [])
        if not confirm(
            self,
            f"从第 {self._preview_ply} 手之后的局面继续对弈？\n\n"
            f"将创建新分支（保留前 {self._preview_ply} 手，原局共 {total} 手），"
            "原历史记录不会被修改。",
            "创建分支并继续",
        ):
            return

        def proceed(save_current: bool) -> None:
            api = self.app.api

            def done(payload):
                if api is not self.app.api:
                    return
                self._after_switch("已创建新分支，正在对弈窗口继续")

            def failed(exc):
                if api is self.app.api:
                    error(self, str(exc))

            self.app.run_async(
                lambda: api.fork_archive(key, ply, save_current=save_current),
                on_done=done, on_error=failed, key="history:fork", coalesce=True,
            )

        self._with_unfinished_guard(proceed)

    def _open_review(self) -> None:
        key = self._selected_key
        if not key or not self._detail:
            return
        if not confirm(
            self,
            "在对弈窗口中载入这局历史棋谱进行复盘？\n\n"
            "会替换当前的活动对局视图（当前未完成对局可选择先保存），历史记录本身不会被修改。",
            "载入复盘",
        ):
            return

        def proceed(save_current: bool) -> None:
            api = self.app.api

            def done(payload):
                if api is not self.app.api:
                    return
                self._after_switch("已在对弈窗口载入复盘")

            def failed(exc):
                if api is self.app.api:
                    error(self, str(exc))

            self.app.run_async(
                lambda: api.load_archive(key, save_current=save_current),
                on_done=done, on_error=failed, key="history:load", coalesce=True,
            )

        self._with_unfinished_guard(proceed)

    def _save_current(self) -> None:
        if not self._requires_service():
            return
        api = self.app.api

        def done(payload):
            if api is not self.app.api:
                return
            if (payload or {}).get("saved"):
                notify(self, "已保存当前对局为中途对局")
                self.reload(force=True)
            else:
                notify(self, "当前没有未完成的进行中对局", mark="ℹ")

        def failed(exc):
            if api is self.app.api:
                error(self, str(exc))

        self.app.run_async(api.park_current, on_done=done, on_error=failed,
                           key="history:park", coalesce=True)

    def _continue_current(self) -> None:
        if not self._requires_service():
            return
        self.app.refresh_game_window()

    def _copy_pgn(self) -> None:
        if not self._detail:
            return
        pgn = str(self._detail.get("pgn") or "")
        if not pgn.strip():
            notify(self, "这局没有可复制的 PGN", mark="ℹ")
            return
        self.clipboard_clear()
        self.clipboard_append(pgn)
        self.update()
        notify(self, "已复制该局 PGN")

    # ── Lifecycle ──────────────────────────────────────────────────────────
    def on_activate(self) -> None:
        self.reload(force=True)

    def on_service_change(self) -> None:
        available = self.app.service.status in ("running", "external")
        self._set_available(available)
        if available:
            self.reload(force=True)
