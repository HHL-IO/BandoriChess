"""Visual editor for LLM, voice and advanced engine/cache settings."""
from __future__ import annotations

from tkinter import Frame, Label

from client import theme
from client.payloads import build_advanced_payload, build_llm_payload, build_voice_payload
from client.ui.pages import Page
from client.ui.widgets import (Button, Card, CardHeader, Choice, Field, Segmented,
                               Slider, Toggle, error, info)


class SettingsPage(Page):
    title = "参数配置"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.configure(bg=theme.BG)
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.presets: list[dict] = []

        self.segment = Segmented(self, [
            ("llm", "大模型与身份"), ("voice", "语音与演出"), ("advanced", "引擎与缓存")
        ], self._show_tab)
        self.segment.grid(row=0, column=0, sticky="w", pady=(0, 10))

        card = Card(self, pad=18)
        card.grid(row=1, column=0, sticky="nsew")
        self.tabs = card.body
        self.tabs.rowconfigure(0, weight=1)
        self.tabs.columnconfigure(0, weight=1)
        self._tab_frames: dict[str, Frame] = {}
        self._build_llm_tab()
        self._build_voice_tab()
        self._build_advanced_tab()
        self._show_tab("llm", notify=False)

        bar = Frame(self, bg=theme.BG, bd=0)
        bar.grid(row=2, column=0, sticky="e", pady=(10, 0))
        Button(bar, "重新读取", variant="ghost", command=self.reload).pack(
            side="left", padx=(0, 8))
        Button(bar, "保存设置", variant="primary", command=self._save).pack(side="left")

    def _make_tab(self, key: str) -> Frame:
        tab = Frame(self.tabs, bg=theme.SURFACE, bd=0, highlightthickness=0)
        tab.grid(row=0, column=0, sticky="nsew")
        self._tab_frames[key] = tab
        return tab

    def _show_tab(self, key: str, *, notify: bool = True) -> None:
        for k, frame in self._tab_frames.items():
            if k == key:
                frame.tkraise()
        if notify and key == "llm":
            pass

    def _build_llm_tab(self) -> None:
        tab = self._make_tab("llm")
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        CardHeader(tab, "大模型与身份", "密钥仅显示掩码").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))
        left = Frame(tab, bg=theme.SURFACE, bd=0)
        left.grid(row=1, column=0, sticky="nw", padx=(0, 20))
        right = Frame(tab, bg=theme.SURFACE, bd=0)
        right.grid(row=1, column=1, sticky="nw")

        self.preset = Choice(left, "服务商预设", [], on_change=self._apply_preset)
        self.preset.pack(fill="x", pady=(0, 10))
        self.api_url = Field(left, "API URL", width=34)
        self.api_url.pack(fill="x", pady=(0, 10))
        self.model_id = Field(left, "模型 ID", width=34)
        self.model_id.pack(fill="x", pady=(0, 10))
        self.api_mode = Choice(left, "API 模式", [
            ("chat_completions", "chat_completions"), ("responses", "responses")
        ])
        self.api_mode.pack(fill="x")

        self.user_name = Field(right, "玩家称呼", width=34)
        self.user_name.pack(fill="x", pady=(0, 10))
        self.api_key = Field(right, "LLM API Key", secret=True,
                             placeholder="（留空保持已存密钥）", width=34)
        self.api_key.pack(fill="x", pady=(0, 8))
        self.clear_key = Toggle(right, "清除已存 LLM Key")
        self.clear_key.pack(anchor="w", pady=(0, 10))
        self.sf_model = Field(right, "SiliconFlow TTS 模型", width=34)
        self.sf_model.pack(fill="x", pady=(0, 10))
        self.sf_key = Field(right, "SiliconFlow TTS Key", secret=True,
                            placeholder="（留空保持已存密钥）", width=34)
        self.sf_key.pack(fill="x")

    def _build_voice_tab(self) -> None:
        tab = self._make_tab("voice")
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        CardHeader(tab, "语音与演出", "台词、口型与音效").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))
        left = Frame(tab, bg=theme.SURFACE, bd=0)
        left.grid(row=1, column=0, sticky="nw", padx=(0, 24))
        right = Frame(tab, bg=theme.SURFACE, bd=0)
        right.grid(row=1, column=1, sticky="nw")

        self.provider = Choice(left, "语音后端", [
            ("云端克隆（SiliconFlow）", "cloud"), ("本地 Qwen3-TTS 0.6B", "local")
        ])
        self.provider.pack(fill="x", pady=(0, 12))
        self.language = Choice(left, "配音语言", [
            ("日语", "Japanese"), ("中文", "Chinese")
        ])
        self.language.pack(fill="x", pady=(0, 14))
        self.voice_enabled = Toggle(left, "启用语音")
        self.voice_enabled.pack(anchor="w", pady=5)
        self.disable_thinking = Toggle(left, "禁用模型思考参数")
        self.disable_thinking.pack(anchor="w", pady=5)

        self.volume = Slider(right, "语音音量", 0.0, 1.0, 0.9)
        self.volume.pack(fill="x", pady=(0, 14))
        self.speed = Slider(right, "语速", 0.5, 2.0, 1.0)
        self.speed.pack(fill="x", pady=(0, 14))
        self.sfx_volume = Slider(right, "落子音效音量", 0.0, 1.0, 0.8)
        self.sfx_volume.pack(fill="x", pady=(0, 14))
        self.availability = Label(right, text="", bg=theme.SURFACE,
                                  fg=theme.MUTED, font=theme.font(9), anchor="w")
        self.availability.pack(anchor="w")

    def _build_advanced_tab(self) -> None:
        tab = self._make_tab("advanced")
        CardHeader(tab, "引擎与缓存策略", " Stockfish 与语音缓存").pack(
            anchor="w", pady=(0, 14))
        self.stockfish_path = Field(tab, "Stockfish 路径（留空自动发现）", width=48)
        self.stockfish_path.pack(fill="x", pady=(0, 12))
        pair = Frame(tab, bg=theme.SURFACE, bd=0)
        pair.pack(fill="x")
        self.cache_days = Field(pair, "语音缓存保留天数（1–90）", width=12)
        self.cache_days.pack(side="left", padx=(0, 20))
        self.cache_max_files = Field(pair, "语音缓存文件上限（20–1000）", width=12)
        self.cache_max_files.pack(side="left")
        self.advanced_info = Label(tab, text="", bg=theme.SURFACE,
                                   fg=theme.MUTED, font=theme.font(9),
                                   wraplength=640, justify="left", anchor="w")
        self.advanced_info.pack(anchor="w", pady=(16, 0))

    def _apply_preset(self, _value: str) -> None:
        for p in self.presets:
            if p.get("id") == self.preset.get():
                self.api_url.set(p.get("api_url", ""))
                self.model_id.set(p.get("model_id", ""))
                self.api_mode.set(p.get("api_mode", "chat_completions"))
                break

    def _apply(self, settings: dict, advanced: dict) -> None:
        self.presets = settings.get("presets", [])
        self.preset.set_values(
            [(p.get("label", p.get("id", "")), p.get("id", "")) for p in self.presets],
            "",
        )
        self.api_url.set(settings.get("llm_api_url", ""))
        self.model_id.set(settings.get("llm_model_id", ""))
        self.api_mode.set(settings.get("llm_api_mode", "chat_completions"))
        self.user_name.set(settings.get("user_name", ""))
        self.api_key.set_placeholder("（留空保持已存密钥）" if settings.get("has_api_key")
                                     else "（未配置）")
        self.clear_key.set(False)
        self.sf_model.set(settings.get("siliconflow_tts_model", ""))
        self.sf_key.set_placeholder("（已配置，留空保持）"
                                    if settings.get("siliconflow_tts_key_masked")
                                    else "（未配置）")
        voice = settings.get("voice", {})
        self.provider.set(voice.get("provider", "cloud"))
        self.language.set(voice.get("language", "Japanese"))
        self.voice_enabled.set(voice.get("enabled", True))
        self.disable_thinking.set(voice.get("llm_disable_thinking", True))
        self.volume.set(voice.get("volume", 0.9))
        self.speed.set(voice.get("speed", 1.0))
        self.sfx_volume.set(voice.get("sfx_volume", 0.8))
        self.availability.configure(
            text=f"语音可用：{'是' if voice.get('available') else '否'}  ·  "
                 f"LLM 配置：{'已配置' if settings.get('configured') else '未配置'}"
        )
        self.stockfish_path.set(advanced.get("engine_stockfish_path", ""))
        self.cache_days.set(str(advanced.get("tts_cache_days", 14)))
        self.cache_max_files.set(str(advanced.get("tts_cache_max_files", 160)))
        self.advanced_info.configure(
            text=f"当前引擎：{advanced.get('engine', '—')}  ·  "
                 f"Stockfish 可用：{'是' if advanced.get('has_stockfish') else '否'}\n"
                 "复盘深度保持固定以保证评分可复现；缓存策略在下次清理时生效。"
        )

    def reload(self) -> None:
        if self.app.service.status not in ("running", "external"):
            return
        self.app.run_async(
            lambda: (self.app.api.get_llm_settings(), self.app.api.get_advanced_settings()),
            on_done=lambda res: self._apply(*res),
            on_error=lambda exc: error(self, str(exc)),
        )

    def _save(self) -> None:
        if self.app.service.status not in ("running", "external"):
            error(self, "服务未运行，请先启动服务")
            return
        llm_payload = build_llm_payload({
            "llm_api_url": self.api_url.get(),
            "llm_model_id": self.model_id.get(),
            "llm_api_mode": self.api_mode.get(),
            "user_name": self.user_name.get(),
            "llm_api_key": self.api_key.get(),
            "clear_api_key": self.clear_key.get(),
            "siliconflow_tts_model": self.sf_model.get(),
            "siliconflow_tts_api_key": self.sf_key.get(),
        })
        voice_payload = build_voice_payload({
            "provider": self.provider.get(),
            "enabled": self.voice_enabled.get(),
            "language": self.language.get(),
            "volume": self.volume.get(),
            "speed": self.speed.get(),
            "sfx_volume": self.sfx_volume.get(),
            "llm_disable_thinking": self.disable_thinking.get(),
        })
        advanced_payload = build_advanced_payload({
            "engine_stockfish_path": self.stockfish_path.get(),
            "tts_cache_days": self.cache_days.get(),
            "tts_cache_max_files": self.cache_max_files.get(),
        })

        def work():
            if llm_payload:
                self.app.api.save_llm_settings(llm_payload)
            if voice_payload:
                self.app.api.save_voice_settings(voice_payload)
            if advanced_payload:
                self.app.api.save_advanced_settings(advanced_payload)
            return self.app.api.get_llm_settings(), self.app.api.get_advanced_settings()

        self.app.run_async(work,
                           on_done=lambda res: (self._apply(*res), info(self, "设置已保存")),
                           on_error=lambda exc: error(self, str(exc)))

    def on_activate(self) -> None:
        self.reload()
