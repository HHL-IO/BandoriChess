# Bandori Chess

在浏览器中与会观察棋盘、说话、做动作的 Live2D 棋手对弈。Python 负责棋局、引擎、台词与语音；浏览器直接渲染 WebGL2 立绘，并按音频播放时间驱动口型。仅监听本机，所有浏览器标签共享一局。

## 在这台电脑上运行

双击 `start.bat`，打开 `http://127.0.0.1:18484/`。再次双击会复用独立版服务。结束服务在启动窗口中按 Ctrl+C；重要棋局请先导出 PGN，重启服务不会保留当前对局。

点「新对局」选棋手，选择服装或勾选「随机服装」。随机服装每局抽一次，刷新保留，再战重新抽取，可能抽中相同的服装。只有一套服装时不提供随机。导入本地模型是当前页面的临时替换，刷新后回到该棋手的内置服装。

棋手会在走子时看向棋盘，在对话中按语气切换动作。例如先思考，再微笑着回应。开启语音时，动作会优先在句中停顿处切换；静音时也能看到动作和表情。

将军、妙手、连续失误和局势逆转都会影响对手的神情。不同棋风的棋手可能迎战，也可能先稳住阵脚。对话结束后表情会保留一会儿，随后几个平静回合逐渐放松。安静模式下也有这些反应。悔棋会恢复当时的棋局情绪，新开一局会重置；好感和信任另行保存。

## 从纯源码启动

使用 Python 3.13 和支持 WebGL2 的浏览器。在本目录中创建虚拟环境，然后用该环境安装 `requirements.txt`：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 play.py
```

不需要桌宠、Qt、Rust 或 Node。没有私有资源时使用原创示例棋手小凛和内置简易引擎。可将 Stockfish 放到 `private/vendor/stockfish/stockfish.exe`，也可以用 `BANDORI_CHESS_STOCKFISH` 指定可执行文件。未配置大模型时使用内置台词。使用「AI 配置」保存自己的服务地址和密钥，「声音」调整云端语音。

## 本地资源约定

- `private/players.json`：棋手数组，字段见 `bandori_chess/personas.py` 的 `ChessPersona`。每项至少包含 `character`（小写字母、数字或下划线）、`display_name`、`band_id`、`band_name`、`elo`、`style_title`、`style_summary`、`accent_color`。
- `private/model_New.zip`：本机模型包。按 `model/<角色>/adv_live2d_*/<名称>.model3.json` 建索引，仅选择具备动作和表情的 `.moc3` 剧情模型，`tomori` 对应棋手 `tomorin`。只展示与棋手表匹配的角色，按需读取选中服装。只有单个模型文件夹时，可直接在新对局中「导入模型」。
- `private/characters/<角色>/soul.md`、`profile.md`：可选人设；`private/portraits/<角色>.png`：可选头像。`tools/portraits.py` 用本地浏览器再生成头像。
- `private/audio_reference/<角色>.mp3` 和同目录 `dialog.json`（角色 ID 到文本的映射）：语音克隆参考音频与台本。云端语音启用预热时会将参考录音和文本提交给配置的语音服务；大模型请求包含人设、对话和棋局信息。
- 可选本地语音（实验特性）：默认使用云端语音；若在本机放置 `private/Qwen3-TTS-12Hz-0.6B-Base` 权重并在 `.runtime/qwen-env` 配置具备 CUDA 与 `qwen_tts` 的独立 Python 环境，可在「声音设置」中切换至本地 Qwen3-TTS 0.6B 离线合成（Windows 笔记本需接通电源）。
- `private/config.json` 保存本机设置，包括服务密钥。`.runtime/chess.db` 保存独立关系进度；其他运行缓存可重建。两处均不随源码分发。

## 验证、许可与免责声明

在本目录使用虚拟环境运行 `python -B -m unittest discover -s tests -v`。完整浏览器验证 `python -B tools/web_smoke.py` 需要本机 Chrome、Playwright、Stockfish 以及本地棋手素材，默认使用离线台词和本地录音。加 `--cloud` 会调用付费服务。

棋盘代码来自本地 BANDORI-PET-REV 项目的对弈扩展。`llm_api_compat.py`、`llm_thinking.py` 和 `relationship.py` 的部分逻辑改编自 HELPMEEADICE/BANDORI-PET-REV，保留原项目 GPL-3.0 许可，见 `LICENSE`。私有模型、录音、角色资料、头像和引擎二进制不包含在源码包中。

网页运行库和示例的构建脚本是 `web_stage/build.mjs`；`web_stage/public/` 附 Mochi2D、fflate、Lucide 许可与第三方声明。需要重建时，将 Mochi2D 0.24.1 源码（提交 `c9076b1e1454332750061774a80dccf999231264`）放到 `.runtime/web-stage-build`，在项目目录执行：

```powershell
npm.cmd install --prefix .runtime/stage-deps --cache .runtime/stage-deps/npm-cache --no-audit --no-fund --no-save --ignore-scripts esbuild@0.25.12 fflate@0.8.2 lucide@0.468.0 @resvg/resvg-js@2.6.2
node web_stage/build.mjs
```

**免责声明**：本项目为非官方、非商业性质的个人技术学习与同人工具项目，与 Bushiroad、Craft Egg 或任何官方机构无关。公开仓库仅分发项目源码与原创示例角色「小凛」（`web_stage/public/lin/`），**不包含、亦不提供**任何商业作品的模型、语音、立绘、角色设定文件或第三方引擎二进制。相关作品名称与角色知识产权均归各自原权利人所有。
