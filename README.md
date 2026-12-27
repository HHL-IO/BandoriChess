<div align="center">

<img src="docs/banner.svg" alt="Bandori Chess Banner" width="100%" />

<br />

[![Python 3.13+](https://img.shields.io/badge/Python-3.13%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#-快速开始)
[![WebGL2 Live2D](https://img.shields.io/badge/Stage-WebGL2%20Cubism%20.moc3-9684ed?style=flat-square)](#-核心特性)
[![Chess Engine](https://img.shields.io/badge/Engine-Stockfish%20UCI%20%2B%20Fallback-7cb556?style=flat-square)](#-核心特性)
[![Zero Bloat](https://img.shields.io/badge/Backend-Zero%20Web%20Framework-f6b94b?style=flat-square)](#-演出与并发架构)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg?style=flat-square)](LICENSE)
[![CI](https://github.com/HHL-IO/BandoriChess/actions/workflows/ci.yml/badge.svg)](https://github.com/HHL-IO/BandoriChess/actions/workflows/ci.yml)

**在浏览器中与会观察棋盘、随局势变换神情、按音频实时对口型的 Live2D 棋手对弈**

[✨ 核心特性](#-核心特性) · [🖼️ 界面预览](#-界面预览) · [🚀 快速开始](#-快速开始) · [🎬 演出与并发架构](#-演出与并发架构) · [📦 本地资源约定](#-本地资源约定) · [⚖️ 许可与免责声明](#-许可与免责声明)

</div>

---

## 🖼️ 界面预览

> 开箱即带原创演示棋手 **「小凛」**（`web_stage/public/lin/`）与内置简易引擎，支持 **经典绿 / 胡桃木 / 冰川蓝 / Roselia 紫 / MyGO 蓝** 五套棋盘主题实时切换。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/arena-live.png" alt="实时对弈与 Live2D 舞台" width="100%" />
      <br />
      <sub><b>⚔️ 实时对弈室</b> · 棋局情绪感知、着法即时评级、好感与信任关系条、WebGL2 半身立绘互动</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/review-panel.png" alt="赛后确定性深度复盘" width="100%" />
      <br />
      <sub><b>📊 赛后深度复盘</b> · 双方准确度与表现分、可交互胜率曲线、十级着法统计与错招一键重下</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/console-encore.png" alt="Encore 桌面控制台：棋局记录与只读预览" width="88%" />
  <br />
  <sub><b>后台场记 · 桌面控制台</b> · 纸张/墨色/玫红视觉、清晰的中英文字体、无整窗重绘的窗口缩放、历史棋局只读预览与分支续下</sub>
</p>

---

## ✨ 核心特性

| 模块 | 亮点说明 |
| :--- | :--- |
| **🎭 棋局情绪与跨局记忆**<br>`table_mood.py` · `relationship.py` | 将军、妙手、连续失误与胜率逆转实时改变对手神情；对话结束后保留柔和待机表情并自然衰减（轻点待机立绘亦有贴合局势的神态回应）。独立存档自动累积你与每位棋手的**交手胜平负、最佳准确度与常下开局记忆**，熟人对局与复仇战自然带出专属寒暄。 |
| **💃 双动作编排与象限视线**<br>`web_actor.js` | 单句台词支持前导与收尾双动作（如先思考再微笑 `[thinking][smile]`），开启语音时优先在句中低音量停顿处平滑切动作；走子、战术画箭、长考陪伴与台词讲解期间自动朝**棋盘对应象限/目标格**与**玩家**之间平滑切换注视焦点。 |
| **🎙️ 25Hz 音频口型与滑子预取**<br>`tts.py` · `local_voice.py` | 落子滑行期间并行预取台词语音并预解码 25Hz 口型包络，回招落地瞬间即可同步出声；暂停、拖动、换人与重开即时闭口不串音。默认支持**云端语音克隆预热与缓存**，亦可选配本机 CUDA **Qwen3-TTS 0.6B** 离线合成（含 `code_predictor` CUDA Graph 加速、旧请求逐帧取消与本地磁盘复读缓存）。 |
| **📊 确定性复盘、开局陪练与错题连闯**<br>`review_engine.py` · `openings.py` | 固定搜索深度、单线程与清哈希保证同一份 PGN 多次复盘评分 100% 可复现；支持开启**少女拿手开局陪练**（前 10 手引导其代表谱系并在脱谱时温和提醒），完赛自动归档错题本并支持**错题连续闯关与已攻克进度追踪**。 |
| **👗 按需衣柜与本地热导入**<br>`web_models.py` | 自动索引本地模型包中带表情与动作的 `.moc3` 服装，按局流式读取选中服装而不全量解压；支持「每局随机换装」（刷新保留、再战重抽），也可在网页内直接临时导入本地单个模型文件夹。 |
| **⚡ 零框架阻塞隔离架构**<br>`server.py` · `game_session.py` | Python 后端仅依赖 `chess` 与 `requests`，不依赖桌宠、Qt、Rust 或 Node。落子与大模型点评异步并行，演出绝不阻塞走棋；棋局版本号 `_revision` 与前端播放序号严格拦截过期回复篡改新局或关系存档。 |

---

## 🚀 快速开始

### 1. 从纯源码启动（开箱即玩）

需要 **Python 3.13** 和支持 **WebGL2** 的现代浏览器（Chrome / Edge / Firefox）。在本目录创建虚拟环境并安装依赖：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 play.py
```

Windows 下配置好 `.venv` 后，日常直接双击 [`start.bat`](start.bat) 即可启动并打开 `http://127.0.0.1:18484/`（再次双击会自动复用已运行的服务；在终端按 `Ctrl+C` 退出）。

也可双击 [`start_client.vbs`](start_client.vbs) 启动**无黑框桌面控制台**：纸张/墨色/玫红的「后台场记」高 DPI 界面，一键启动/停止服务、可视化配置大模型/语音/引擎与缓存策略、只读检查当前对局、棋手关系、历史错题与运行缓存。控制台用独立的 WebView2 对弈窗口显示棋盘，不会复用 Chrome/Edge 的用户配置。首次从源码运行前，在项目 `.venv` 中执行 `python tools/build_exe.py --viewer-only` 生成窗口组件；关闭控制台会一并停止由它启动的服务。

控制台细节：支持 `Ctrl+1`～`Ctrl+5` 切换页签、键盘操作与焦点环；「服务总览」里的端口/项目目录需点「应用启动选项」（或回车/失焦）保存，运行中改端口会在重启服务后生效，不会丢失旧进程；本地语音预热在服务可访问后于后台进行，状态显示在服务页与 `/api/health`；缺少 WebView2 Runtime 或独立窗口组件时可回退到系统浏览器打开。关闭控制台前若服务仍在运行会先确认，并在后台优雅停止。

**棋局记录与分支续下**：控制台新增「棋局记录」页，可搜索/筛选最近 80 局历史与**中途对局**；点选后以**只读小棋盘 + 走子列表**逐手预览（控制台不做交互棋盘）。支持「从此处继续」创建**新分支**（原历史记录保留，继承对手、执色、Elo、开局与用时，从原局第 N 手前的局面重新开始）、「打开复盘」在对弈窗口载入历史棋谱、复制 PGN，以及「保存当前为中途对局」。切换对局（新局 / 导入 / 载入 / 错题 / 分支）前，若当前对局尚未完成，控制台与网页都会询问**保存为中途对局 / 不保存继续 / 取消**；顶栏「刷新对弈」可关闭并重载对弈窗口。后端新增 `GET /api/archive/detail`、`GET /api/archive?limit=`、`POST /api/archive/fork`、`POST /api/archive/park_current` 及替换接口的 `save_current` 选项；`match_history` 通过增量列迁移兼容旧数据库。

**客户端 2.3.1（Encore）**：控制台视觉改为「后台场记」——纸张底色、墨色顶栏与玫红信号色；启动时从 Tk 实际可见的字体中解析 `Noto Sans SC` / `Inter` / `Cascadia Mono`，不再把不存在的 `Segoe UI Variable` 回退成宋体。`client/ui/winutil.py` 在构建页面前清除 `TkTopLevel` / `TkChild` 两个原生窗口类的 `CS_HREDRAW|CS_VREDRAW` 标志（控制台有 450+ 原生子窗口，原先拖拽缩放会触发整窗反复擦除重绘），并用 DWM 将 Windows 11 标题栏染成墨色；按钮无变化时不重绘、滚动条改为轻量自绘、棋局记录页改为无嵌套滚动的自适应双栏。Web 对弈界面同步改为「after-hours stage」：墨色舞台、奶油字幕卡、玫红主操作，顶栏与按钮的 emoji 换成线性 SVG，保留原三栏棋盘布局、五套棋盘主题与全部交互。2.3.1 修复 POSIX 下已退出但尚未被父进程回收的僵尸子进程仍被 `kill(pid, 0)` 判为存活、导致外部服务停止在 Linux CI 上等待超时的问题。

### Windows EXE 发行版

当前已构建的 Windows 文件夹发行版位于 `桌面对弈-WebView2/`。日常请双击 [`桌面对弈-WebView2/BandoriChessConsole.exe`](桌面对弈-WebView2/BandoriChessConsole.exe) 启动**无黑框桌面控制台**；整个文件夹需要一起保留。它内含 Python 3.13、Tkinter、后端服务、公开 WebGL2 前端资源及独立对弈窗口组件，**无需安装 Python 或启动脚本**。对弈窗口等待本机服务健康检查通过后才打开；如果未能打开，窗口会显示错误状态与重试按钮，控制台也会记录具体错误。关闭控制台会一并停止由它启动的服务。

EXE 不打包 `private/` 和 `.runtime/`（私有素材、密钥、关系库与续盘快照）。将其放在本项目目录（与 `private/` 同级）即可直接使用现有棋手、模型、语音与存档；放到其他目录时可在控制台「服务总览 → 项目目录」或环境变量 `BANDORI_CHESS_HOME` 指定数据目录，未指定时也会以原创示例角色「小凛」和内置引擎运行。需要重新构建时，在项目 `.venv` 安装 `pyinstaller` 后执行 `python tools/build_exe.py --copy-root`。该命令重新生成 `dist/BandoriChessConsole/` 并更新上面的发行文件夹；`dist/` 是可再生构建产物，不需要时可以删除。

仓库根目录的旧 EXE 副本、`dist/`、`.runtime/exe-build/`、`.runtime/exe-tmp/` 和 `.runtime/*-smoke-*/` 都是可再生的构建或验收产物，不作为日常运行依赖。清理时只删除已确认的具体目录；保留 `.runtime/` 中的 `active_game.json`、`chess.db`、用户设置、浏览器配置、模型环境、WebView2 SDK/组件和服务资源。不要清空 `.runtime/`。

### 2. 可选增强配置

- **接入 Stockfish 强引擎（GPL-3.0）**：未安装外部引擎时使用内置 Python 简易引擎；从 [Stockfish 官网](https://stockfishchess.org/download/) 或 [GitHub Releases](https://github.com/official-stockfish/Stockfish/releases) 下载可执行文件放到 `private/vendor/stockfish/stockfish.exe`（或设置环境变量 `BANDORI_CHESS_STOCKFISH` 指向可执行文件），即可解锁高水平棋风模拟与深度复盘。
- **配置大模型与语音**：未配置大模型时自动使用角色内置离线台词；点击页面右上角 **「🔑 AI 配置」** 可接入兼容接口自定义台词生成，点击 **「🔊 声音」** 可调整落子音效、中/日语配音及云端/本地语音后端。
- **可选本地 Qwen3-TTS 0.6B 语音权重（Apache-2.0）**：如需离线语音合成，请从官方源 [Qwen3-TTS-12Hz-0.6B-Base · Hugging Face](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) 或 [ModelScope 魔搭（国内推荐）](https://modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base) 自行下载权重，放到 `private/Qwen3-TTS-12Hz-0.6B-Base/`（本仓库不托管大体积模型权重）。

> [!TIP]
> **对局操作小贴士**
> - **战术标记**：在棋盘上**按住鼠标右键拖动**可绘制战术箭头，右键单击格子可高亮标记。
> - **快捷导航**：按 `F` 键翻转棋盘视角，使用 `←` / `→` / `Home` / `End` 逐手回看历史局面。
> - **棋谱与自动续盘**：当前对局（含服装、棋钟、情绪与对话）自动保存在本机 `.runtime/active_game.json`，重启服务自动续盘；完赛棋谱与关键失误自动归入左侧 **「🎯 错题」** 栏，亦可通过 **「📋 PGN / FEN 导入导出」** 随时导入外部棋谱。

---

## 🎬 演出与并发架构

```mermaid
flowchart LR
    Move["玩家落子 / 引擎回招"] --> Session["ChessGameSession<br>更新 _revision 与着法评级"]
    Session --> Mood["TableMood 状态机<br>按棋风计算警觉、欣喜、关切与余韵"]
    Session -.->|异步并行 · 不阻塞走棋| LLM["Companion 大模型 / 离线台本<br>中文台词 + 日文配音 + 双动作标签"]
    LLM --> Voice["语音合成层<br>云端克隆 MP3 / 本地 Qwen3-TTS WAV"]
    Mood --> Stage["浏览器 WebGL2 舞台 60Hz<br>视线切换 · 停顿处双动作过渡 · 25Hz 口型"]
    Voice --> Stage
```

<details>
<summary><b>📂 点击展开项目目录结构</b></summary>

```text
BandoriChess/
├── play.py                     # 本地 Web 服务启动入口（默认 127.0.0.1:18484）
├── start.bat                   # Windows 一键启动/复用脚本
├── start_client.vbs            # Windows 无黑框启动桌面控制台
├── 桌面对弈-WebView2/           # 本机 Windows 文件夹发行版（BandoriChessConsole.exe）
├── requirements.txt            # 纯净依赖清单（仅 chess 与 requests）
├── .github/workflows/ci.yml    # GitHub Actions：JS 语法检查、离线回归测试与源码包校验
├── bandori_chess/
│   ├── server.py               # 多线程 HTTP 服务、静态资源、语音与错题归档接口
│   ├── game_session.py         # 棋局生命周期、异步点评、版本隔离 (_revision)、自动续盘快照与错题提取
│   ├── review_engine.py        # Stockfish UCI / 内置回退引擎与确定性复盘分析
│   ├── table_mood.py           # 棋局短期情绪状态机与跨回合衰减
│   ├── openings.py             # ECO 开局库识别与角色偏好开局引导
│   ├── personas.py             # 棋手档案契约与无私有素材时的「小凛」默认回退
│   ├── companion.py            # 棋局上下文提示词、双语标签解析与双动作提取
│   ├── relationship.py         # 独立 SQLite 好感度、信任度、互动记录与历史对局/错题归档
│   ├── tts.py                  # 云端语音克隆预热、MP3 时长解析与磁盘缓存
│   ├── local_voice.py          # 可选本地 Qwen3-TTS 0.6B 子进程：CUDA Graph 加速、逐帧取消与 WAV 缓存
│   ├── web_models.py           # 本地 .moc3 模型 ZIP 按需索引与衣柜映射
│   ├── settings.py             # 并发安全的本机配置读写（隔离在 private/）
│   └── static/                 # 前端棋盘、复盘图表、音频口型采样与 WebGL2 演员控制
├── web_stage/
│   ├── build.mjs               # WebGL2 Cubism 运行库构建脚本
│   └── public/                 # 编译产物 runtime.js、第三方声明与原创模型「小凛 (lin)」
├── client/                     # Tkinter 桌面控制台：服务管理、棋局记录/预览、参数配置、数据检查与诊断（含 winutil 快速缩放）
├── tools/                      # EXE 构建、头像截图生成、浏览器冒烟与白名单源码打包
├── tests/                      # 126 项全链路离线回归测试（含客户端核心层与界面冒烟）
└── dist/                       # 重新构建时生成的临时发行目录
```

</details>

---

## 📦 本地资源约定

公开仓库不捆绑任何私有角色包或密钥。你可以通过在项目根目录创建 `private/` 目录（已被 `.gitignore` 忽略，不会随 Git 提交）按以下约定扩展本地棋手与语音：

| 路径 | 用途与格式约定 |
| :--- | :--- |
| `private/players.json` | 棋手配置数组，字段定义见 [`bandori_chess/personas.py`](bandori_chess/personas.py) 的 `ChessPersona`（至少包含 `character`、`display_name`、`band_id`、`band_name`、`elo`、`style_title`、`style_summary`、`accent_color`）。 |
| `private/model_New.zip` | 本机模型压缩包。按 `model/<角色>/adv_live2d_*/<名称>.model3.json` 自动建索引，仅加载具备动作和表情的 `.moc3` 模型（`tomori` 自动映射棋手 `tomorin`），仅展示与 `players.json` 取交集的角色并按需流式读取。单个模型目录亦可直接在「新对局 → 导入模型」临时载入。 |
| `private/characters/<角色>/` | 可选角色人设文档（`soul.md`、`profile.md`），供大模型生成贴合性格的棋评与闲聊。 |
| `private/portraits/<角色>.png` | 可选选人界面缩略头像；可使用 [`tools/portraits.py`](tools/portraits.py) 调用本地浏览器自动渲染生成。 |
| `private/audio_reference/` | 放置 `<角色>.mp3` 与同目录 `dialog.json`（角色 ID 到参考台本的映射），用于语音克隆参考。启用云端语音预热时会将参考音频与文本提交至你配置的语音服务。 |
| `private/vendor/stockfish/stockfish.exe` | **可选强引擎（GPL-3.0）**：从 [Stockfish 官网](https://stockfishchess.org/download/) 或 [GitHub Releases](https://github.com/official-stockfish/Stockfish/releases) 获取，用于解锁高水平棋风模拟与确定性深度复盘（也可通过环境变量 `BANDORI_CHESS_STOCKFISH` 指定路径）。 |
| `private/Qwen3-TTS-12Hz-0.6B-Base/` | **可选本地离线语音（Apache-2.0，实验特性）**：从官方源 [Hugging Face](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) 或 [ModelScope 魔搭](https://modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base) 下载模型权重，并在 `.runtime/qwen-env` 配置含 CUDA 与 `qwen_tts` 的独立 Python 环境后，可在「声音设置」切换至本地合成。启动时自动预加载模型并在独立子进程内运行，新请求/新对局会立即取消在途旧句，同句复读命中 `.runtime/tts_cache` 本地缓存，切回云端后子进程退出并释放显存。 |
| `private/config.json` & `.runtime/` | `private/config.json` 保存本机设置与 API 密钥；`.runtime/chess.db` 保存关系进度与历史对局/错题；`.runtime/active_game.json` 保存当前对局以便重启续盘；其余运行缓存均可自动重建。 |

<details>
<summary><b>⬇️ 一键从官方源下载 Qwen3-TTS 0.6B 权重命令</b></summary>

```powershell
# 国内推荐：ModelScope（魔搭）
modelscope download --model Qwen/Qwen3-TTS-12Hz-0.6B-Base --local_dir private/Qwen3-TTS-12Hz-0.6B-Base

# 海外推荐：Hugging Face
huggingface-cli download Qwen/Qwen3-TTS-12Hz-0.6B-Base --local-dir private/Qwen3-TTS-12Hz-0.6B-Base
```

</details>

---

## 🛠️ 验证与构建

在本目录使用虚拟环境运行后端单元测试：

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

当前共 **126 项**离线回归测试，覆盖对局/复盘（含实时进度与换局即刻取消）/走子引擎搜索去重/开局陪练/语音抢占/续盘/跨局交手记忆/每角色衣柜记忆/错题连续闯关持久化/棋钟超时（含 FIDE 子力不足判和），以及 `HTTP/1.1` 长连接、LLM 连接池、模型与静态资源 ETag、配置与人设签名缓存、云端与本地语音缓存治理、只读诊断接口与桌面控制台核心层等。客户端部分另覆盖异步任务通道并发/去重/关闭、运行中换端口重启与启动取消、外部服务停止回退、先监听后本地语音预热、诊断报告 URL/路径/日志脱敏、单实例锁并发与陈旧锁接管、POSIX 未回收僵尸进程判定与外部服务停止、Windows `TkTopLevel`/`TkChild` 快速缩放窗口类样式清理，以及可跳过显示的 Tk 界面冒烟（含上述类样式的集成断言）。棋局历史部分覆盖归档详情与旧库增量迁移、中途保存、`save_current` 替换、新分支与不回写原记录、历史查看到落子/重下自动转分支、终局分支拒绝、无 `moves_json` 旧记录的 PGN 回退、快照恢复分支元数据、离线分支问候，以及只读棋盘预览的 FEN/SAN/UCI 纯逻辑。

完整浏览器冒烟测试 `python -B tools/web_smoke.py` 需要本机 Chrome、Playwright、Stockfish 及本地棋手素材（默认使用离线台词与本地参考音频；传入 `--cloud` 会真实调用已配置的付费云端服务）。

<details>
<summary><b>🔧 重建 WebGL2 运行库（<code>web_stage/public/runtime.js</code>）</b></summary>

仓库已附带预构建的 `web_stage/public/runtime.js` 及 Mochi2D、fflate、Lucide 许可声明，日常运行**无需安装 Node.js**。如需自行重建，请将 Mochi2D `0.24.1` 源码（提交 `c9076b1e1454332750061774a80dccf999231264`）放入 `.runtime/web-stage-build`，然后在项目目录执行：

```powershell
npm.cmd install --prefix .runtime/stage-deps --cache .runtime/stage-deps/npm-cache --no-audit --no-fund --no-save --ignore-scripts esbuild@0.25.12 fflate@0.8.2 lucide@0.468.0 @resvg/resvg-js@2.6.2
node web_stage/build.mjs
```

</details>

---

## ⚖️ 许可与免责声明

- **开源许可**：本项目棋盘代码衍生自本地 `BANDORI-PET-REV` 对弈扩展，`llm_api_compat.py`、`llm_thinking.py` 与 `relationship.py` 的部分逻辑改编自 [HELPMEEADICE/BANDORI-PET-REV](https://github.com/HELPMEEADICE/BANDORI-PET-REV)，遵循原项目 **[GNU GPL-3.0](LICENSE)** 开源协议分发。`web_stage/public/` 内附第三方依赖（Mochi2D、fflate、Lucide 等）的各自开源许可全文（详见 [`web_stage/public/notices.txt`](web_stage/public/notices.txt)）。

> [!IMPORTANT]
> **非官方同人项目免责声明**  
> 本项目为非官方、非商业性质的个人技术学习与同人工具项目，与 Bushiroad、Craft Egg 或任何官方机构无任何关联。  
> 公开仓库**仅分发**项目源代码与原创示例角色「小凛」（`web_stage/public/lin/`）及配套演示图，**不包含、亦不提供**任何商业作品的模型、语音录音、立绘头像、角色设定文件或第三方引擎二进制。相关商业作品名称与角色知识产权均归各自原权利人所有。
