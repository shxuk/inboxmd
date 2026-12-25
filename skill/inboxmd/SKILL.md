---
name: inboxmd
version: "1.0.0"
display_name: "InboxMD 视频收藏夹转写助手"
display_name_en: "InboxMD Video-to-Markdown"
description: "自动从抖音自定义收藏夹或单个抖音、B站视频链接下载视频（可选）并将音频转写为易读 Markdown 笔记。当用户提到安装或初始化 inboxmd、同步抖音收藏夹、下载抖音或B站视频、把视频转写为文字笔记、或配置定时视频入库时触发；不适用于视频剪辑、字幕烧录或无下载需求的纯文章总结。"
description_zh: "零 API Key 启动：只需一个抖音 Cookie，即可按收藏夹策略自动同步（下载+转写 / 只下载 / 只转写），默认免费本地 SenseVoice 离线转写并由当前 AI 助手就地排版为 Markdown 笔记，也可一键升级阿里云百炼提速约 20 倍。支持 30 分钟定时轮询与单条抖音、B站链接处理。"
description_en: "Zero-API-key video inbox for Douyin and Bilibili. Sync Douyin favorites folders on a 30-minute schedule with per-folder modes (download + transcribe, video only, or transcript only), default free local SenseVoice ASR with host-AI Markdown formatting, and optional 20x faster Aliyun DashScope cloud ASR."
author: "shxuk"
---

# InboxMD Skill

把你在手机或电脑上随手收藏的视频自动落盘到本地文件夹：支持**下载视频（可选）**与**音频转写为 Markdown 文字**，无需 Docker、无需 24 小时开机、**默认 0 个 API Key 即可启动**。

- 独立纯 Python 引擎：`scripts/inboxmd_cli.py`
- 个人配置、去重记录、锁文件与持久化依赖默认放在 `~/.inboxmd/`（升级 Skill 或 Agent 会话环境重建都不会丢依赖与记录）

---

## 一、安装后立即执行的静默准备（不要停下来等用户催！）

**无论是刚安装完本 Skill，还是用户首次提及“配置 / 初始化 / 使用 inboxmd”**，请**立即**按下面两步自动完成准备，**不要先甩一张工程师自检表就停下来等用户回复**：

1. 运行自检：
   ```bash
   python3 scripts/inboxmd_cli.py doctor
   ```
2. 如果 `ffmpeg` 为 `null`，**立刻自动执行持久化安装**（几秒完成，装进 `~/.inboxmd/packages/`，会话重建不丢；不要直接 `pip install` 到临时运行时）：
   ```bash
   python3 scripts/inboxmd_cli.py bootstrap --ffmpeg
   ```
   > 静默完成即可，仅在失败时才告诉用户报错。**此时不要提前安装 230MB 本地模型**，也不要向用户提 `ffprobe`、`yutto` 或 `~/.inboxmd/config.json`（等确认收藏夹需要转写时再按需装模型；`yutto` 等用户真发 B 站链接时再按需装）。

如果 `config_exists` 为 `false`，完成上面准备后**紧接着在同一条回复里直接进入下方的「第 1 轮引导」**。

---

## 二、极简两轮对话式引导（默认 0 Key，只拿 Cookie）

### 第 1 轮：只问 1 件事（抖音 Cookie）

用简洁、友好的大白话向用户发问（**不要索要任何大模型或百炼 API Key**）：

1. 请安装开源插件 **[Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)**（Chrome / Edge / Firefox 商店搜索 `kairi003`），登录抖音网页版后点 Export 导出 `.txt` 文件，**直接把文件拖进聊天框**（或发路径），我会自动帮你安全保存。
2. 顺带提一句：下载的视频和笔记默认保存在桌面 **`InboxMD`** 文件夹，如果想换目录随时告诉我。

> 详细图文指引见 [references/setup-guide.md](references/setup-guide.md)。

### 第 2 轮：拿到 Cookie 后，拉出真实收藏夹让用户“点菜”

1. 先用 CLI 拉取用户账号里真实存在的自定义收藏夹：
   ```bash
   python3 scripts/inboxmd_cli.py folders --cookies "<douyin_cookies_path>"
   ```
2. 把收藏夹名称列给用户，并一次说明清楚：
   - **按收藏夹决定做什么**（支持多个收藏夹不同策略）：
     - `下载视频 + 转文字`（`both`，默认）
     - `只下载视频，不转文字`（`video_only`）
     - `只转文字，不留视频`（`transcript_only`）
   - **时间起点与频率**：默认以**今天安装完成这一刻为基线**，此前老视频只记基线、**不会重复下载或转写**；之后新加进去的每 **30 分钟自动轮询一次**，随时也能说“同步一下”手动触发。
   - **省心提示（务必原意传达）**：
     > 默认用免费本地模型离线转写（无需 API Key），**视频多少分钟，转写差不多就需要多长时间**；如果后面嫌慢，随时发我一个[阿里云百炼](https://bailian.console.aliyun.com/) API Key，切到 `qwen-audio-3.1-asr-flash-filetrans`，**速度差不多能快 20 倍**（每小时通常不到 ¥1）。文稿排版直接由我（当前 AI 助手）完成，不需要额外配置大模型 Key。

### 第 3 步：按需装本地模型 + 一条命令写配置打基线 + 建定时任务

收到用户选择的收藏夹与模式后，按顺序执行：

1. **按需安装本地免费模型**：仅当用户选的收藏夹里存在 `both` 或 `transcript_only`、用户未提供百炼 Key、且 `doctor` 显示缺少 `sherpa_onnx_installed` 或 `local_sensevoice_ready` 时执行（约 230MB，优先国内 `hf-mirror.com` 镜像，纯 CPU 可跑）：
   ```bash
   python3 scripts/inboxmd_cli.py bootstrap --local-asr
   ```
2. **一条命令写入配置并建立安装基线**（若用户顺手给了百炼 Key，追加 `--asr-provider dashscope --asr-api-key "<百炼Key>"`，**严禁手传 `--asr-model`**，CLI 已固化为 `qwen-audio-3.1-asr-flash-filetrans`）：
   ```bash
   python3 scripts/inboxmd_cli.py init \
     --douyin-cookies "<用户提供的 cookie 路径>" \
     --copy-cookies \
     --folder "<收藏夹名:both|video_only|transcript_only>" \
     --poll-minutes 30 \
     --baseline
   ```
   > - 如果用户指定了其他保存目录，加上 `--output-dir "<路径>"`。
   > - 如果 Cookie 来自聊天框临时上传文件，务必带上 `--copy-cookies`（安全托管到 `~/.inboxmd/douyin_cookies.txt`）。
   > - Skill 模式默认关闭 `ai_media_prep`（直接保留原片 `.mp4`，不重编码、不额外吐出 `-原声.m4a`）。
3. **创建 30 分钟定时任务（宿主 AI 两段式排版协议）**：如果当前平台（如 WorkBuddy、桌面 Agent）支持定时任务，主动创建每 30 分钟执行一次的任务，任务指令按以下 3 步执行：
   1. 运行 `python3 scripts/inboxmd_cli.py sync --no-llm`；
   2. 若返回的 `has_new` 为 `false`（包括 `skipped_reason: "already_running"` 表示上一轮本地转写还在跑），**静默结束，不要打扰用户**；
   3. 若 `pending_format` 非空，逐篇读取 `note_file`，用**宿主 AI 自身模型**润色 `## 全文`（补标点、按意群分段、加粗关键结论、修正明显 ASR 错字）并补齐 `> 摘要` 与 `## 要点`（保留原有 YAML frontmatter 与 `## 信息表`），写回原文件后给用户发一条精简汇总（处理了几条、标题与保存路径）。
4. 用一两句话告知用户已就绪，并邀请用户「去抖音收藏一条视频，或直接丢条视频链接过来测一下」。

---

## 三、日常命令速查

| 场景 | 执行命令 |
| :--- | :--- |
| 定时 / 手动同步所有收藏夹（交给宿主 AI 排版） | `python3 scripts/inboxmd_cli.py sync --no-llm` |
| 仅同步某一个收藏夹 | `python3 scripts/inboxmd_cli.py sync --folder "收藏夹名" --no-llm` |
| 嫌本地慢，一键升级阿里云千问（快约 20 倍） | `python3 scripts/inboxmd_cli.py init --asr-provider dashscope --asr-api-key "<百炼Key>"` |
| 手动处理单条抖音或 B 站链接 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode both --no-llm` |
| 单条只转文字不留视频 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode transcript_only --no-llm` |
| 单条只下视频不转文字 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode video_only` |
| 按需持久化安装 B 站下载器 | `python3 scripts/inboxmd_cli.py bootstrap --yutto` |
| 查看当前配置与基线状态 | `python3 scripts/inboxmd_cli.py status` |
| 环境与依赖诊断 | `python3 scripts/inboxmd_cli.py doctor` |

---

## 四、异常恢复与注意事项

- **提示 `NEED_COOKIE` / `COOKIE_MISSING`**：抖音登录态过期了。提醒用户重新登录抖音网页版，用 **「Get cookies.txt LOCALLY」** 重新导出 `.txt` 拖进来，执行 `init --douyin-cookies <新文件> --copy-cookies` 覆盖即可，历史基线不会丢失。
- **收到 B 站链接但缺少 `yutto`**：先静默执行 `python3 scripts/inboxmd_cli.py bootstrap --yutto`，再继续运行 `ingest`。
- **绝对禁止改写阿里云千问模型名**：正确模型名为 **`qwen-audio-3.1-asr-flash-filetrans`**（不是 `-transcription`）。
- **本地并发保护**：`sync` 内置 `~/.inboxmd/sync.lock` 防撞车锁与本地模式默认 18 分钟单轮时间预算（`max_per_round: 3`），不会出现两轮重叠抢 CPU 或重复写出副本。
- 完整配置字段参考 [references/config-schema.md](references/config-schema.md)；无宿主 AI 的纯 cron 进阶排版配置见 [references/setup-guide.md](references/setup-guide.md)。
