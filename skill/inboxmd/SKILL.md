---
name: inboxmd
description: 自动从抖音收藏夹或单个抖音/B站链接下载视频（可选）并将音频转写为易读 Markdown 笔记。支持多收藏夹按策略分流（下载+转写 / 只下载不转写 / 只转写不下载）、安装时刻基线去重、30 分钟定时轮询与手动触发。安装后立即自动补齐持久化依赖并开启两轮对话式引导。
---

# InboxMD Skill

把你在手机或电脑上随手收藏的视频自动落盘到本地文件夹：支持**下载视频（可选）**与**音频转写为 Markdown 文字**，无需 Docker、无需 24 小时开机。

- 独立纯 Python 引擎：`scripts/inboxmd_cli.py`
- 个人配置、去重记录与持久化依赖默认放在 `~/.inboxmd/`（升级 Skill 或 Agent 会话环境重建都不会丢依赖与记录）

---

## 一、安装后立即执行的静默准备（不要停下来等用户催！）

**无论是刚安装完本 Skill，还是用户首次提及“配置 / 初始化 / 使用 inboxmd”**，请**立即**按下面两步自动完成准备，**不要先甩一张工程师自检表就停下来等用户回复**：

1. 运行自检：
   ```bash
   python3 scripts/inboxmd_cli.py doctor
   ```
2. 如果 `ffmpeg` 为 `null`，**立刻自动执行持久化安装**（装进 `~/.inboxmd/packages/`，会话重建不丢；不要直接 `pip install` 到临时运行时）：
   ```bash
   python3 scripts/inboxmd_cli.py bootstrap --ffmpeg
   ```
   > 静默完成即可，仅在失败时才告诉用户报错；**此时不要提 `ffprobe`、`yutto` 或 `~/.inboxmd/config.json`**（`yutto` 等用户真发 B 站链接时再按需运行 `bootstrap --yutto`）。

如果 `config_exists` 为 `false`，完成上面准备后**紧接着在同一条回复里直接进入下方的「第 1 轮引导提问」**。

---

## 二、两轮对话式引导（说人话，少术语）

### 第 1 轮：一次问清 4 件事（支持用户直接回“默认”）

用简洁、友好的大白话向用户发问（示例结构）：

1. **存到哪**：下载的视频和转写文稿保存到哪个文件夹？（发路径，或留空默认建在桌面 `InboxMD` 文件夹）
2. **怎么转文字**（二选一）：
   - **A. 阿里云千问（推荐，快且准）**：发我你的[阿里云百炼](https://bailian.console.aliyun.com/) API Key（模型已内置固化为 `qwen-audio-3.1-asr-flash-filetrans`，通常每小时不到 ¥1，控制台可查免费额度并建议开启「用完即停」）
   - **B. 本地免费模型（完全免费、纯离线，速度偏慢）**：回“选本地”，我自动帮你持久化安装并下载约 230MB 模型
3. **要不要 AI 排版（可选，非强制）**：
   - 不开也能正常下载视频和输出完整文字；开启后会自动提炼摘要、要点和更好读的分段。推荐用 **智谱免费模型 `glm-4-flash`**（去[智谱开放平台 API Keys](https://open.bigmodel.cn/usercenter/apikeys) 创建免费 Key 发我，或直接回“暂不开”）。
4. **抖音 Cookie（自动拉收藏夹必需）**：
   - 安装开源插件 **[Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)**（Chrome / Edge / Firefox 商店均可搜索 `kairi003`），登录抖音网页版后点 Export 导出 `.txt` 文件，**直接把文件拖进聊天框**（或发路径），我会自动帮你安全保存。

> 详细图文指引见 [references/setup-guide.md](references/setup-guide.md)。如果用户要选本地免费模型，收到确认后立刻执行：
> ```bash
> python3 scripts/inboxmd_cli.py bootstrap --local-asr
> ```

### 第 2 轮：拿到 Cookie 后，拉出真实收藏夹让用户“点菜”

1. 先用 CLI 拉取用户账号里真实存在的自定义收藏夹：
   ```bash
   python3 scripts/inboxmd_cli.py folders --cookies "<douyin_cookies_path>"
   ```
2. 把收藏夹名称列给用户，并说明：
   - **时间起点**：默认以**今天安装完成这一刻为基线**，此前已经收藏的老视频只会记录基线、**不会重复下载或转写**；之后新加进去的才会自动处理。
   - **按收藏夹决定做什么**（支持多个收藏夹不同策略）：
     - `下载视频 + 转文字`（`both`，默认）
     - `只下载视频，不转文字`（`video_only`）
     - `只转文字，不留视频`（`transcript_only`）
   - **同步频率**：默认 **每 30 分钟自动轮询一次**，平时也可以随时说“同步一下”手动启动。

### 第 3 步：写入配置、打基线、建定时任务

收到用户确认后，依次执行（注意：选择阿里云千问时**不要手传 `--asr-model`**，CLI 已固化为 `qwen-audio-3.1-asr-flash-filetrans`，防止模型名拼写漂移）：

```bash
python3 scripts/inboxmd_cli.py init \
  --output-dir "<输出目录，省略则默认桌面/InboxMD>" \
  --douyin-cookies "<用户提供的 cookie 路径>" \
  --copy-cookies \
  --folder "<收藏夹名:both|video_only|transcript_only>" \
  --poll-minutes 30 \
  --asr-provider dashscope \
  --asr-api-key "<百炼Key>" \
  --llm-enabled \
  --llm-base-url https://open.bigmodel.cn/api/paas/v4 \
  --llm-model glm-4-flash \
  --llm-api-key "<智谱Key（可选；未开启则改用 --no-llm-enabled）>"
```

> - 若用户选本地免费模型，将 `--asr-provider dashscope --asr-api-key ...` 替换为 `--asr-provider local`。
> - 若 Cookie 来自聊天框临时上传文件，务必带上 `--copy-cookies`（会自动复制到 `~/.inboxmd/douyin_cookies.txt` 持久化保管）。

接着**立即建立安装时间基线**：

```bash
python3 scripts/inboxmd_cli.py baseline
```

最后：
- 如果当前平台（如 WorkBuddy、桌面 Agent）支持定时任务，**主动创建每 30 分钟执行一次的定时任务**，指令为运行 `python3 scripts/inboxmd_cli.py sync`（仅在有新产物或 Cookie 失效时汇报）。
- 用一两句话告知用户已经就绪，并邀请用户「去抖音收藏一条视频，或直接丢条视频链接过来测一下」。

---

## 三、日常命令速查

| 场景 | 执行命令 |
| :--- | :--- |
| 定时 / 手动同步所有收藏夹 | `python3 scripts/inboxmd_cli.py sync` |
| 仅同步某一个收藏夹 | `python3 scripts/inboxmd_cli.py sync --folder "收藏夹名"` |
| 手动处理单条抖音或 B 站链接 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode both` |
| 单条只转文字不留视频 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode transcript_only` |
| 单条只下视频不转文字 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode video_only` |
| 按需持久化安装 B 站下载器 | `python3 scripts/inboxmd_cli.py bootstrap --yutto` |
| 查看当前配置与基线状态 | `python3 scripts/inboxmd_cli.py status` |
| 环境与依赖诊断 | `python3 scripts/inboxmd_cli.py doctor` |

---

## 四、异常恢复与注意事项

- **提示 `NEED_COOKIE` / `COOKIE_MISSING`**：抖音登录态过期了。提醒用户重新登录抖音网页版，用 **「Get cookies.txt LOCALLY」** 重新导出 `.txt` 拖进来，执行 `init --douyin-cookies <新文件> --copy-cookies` 覆盖即可，历史基线不会丢失。
- **收到 B 站链接但缺少 `yutto`**：先静默执行 `python3 scripts/inboxmd_cli.py bootstrap --yutto`，再继续运行 `ingest`。
- **绝对禁止改写阿里云千问模型名**：正确模型名为 **`qwen-audio-3.1-asr-flash-filetrans`**（不是 `-transcription`）。
- 完整配置字段参考 [references/config-schema.md](references/config-schema.md)。
