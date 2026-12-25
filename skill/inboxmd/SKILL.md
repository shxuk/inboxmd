---
name: inboxmd
description: 自动从抖音收藏夹或单个抖音/B站链接下载视频（可选）并将音频转写为易读 Markdown 笔记。支持多收藏夹按策略分流（下载+转写 / 只下载不转写 / 只转写不下载）、安装时刻基线去重、30 分钟定时轮询与手动触发，适用于 WorkBuddy、支持本地 Skill 的桌面 Agent 与定时任务环境。
---

# InboxMD Skill

将你在手机或电脑上随手收藏的视频自动落盘到本地文件夹：支持**下载视频（可选）**与**音频转写为 Markdown 文字**，无需 Docker、无需 24 小时开机。

本技能附带独立纯 Python 引擎 `scripts/inboxmd_cli.py`，用户配置与状态默认存放在 `~/.inboxmd/`（升级 Skill 不会覆盖个人配置与去重记录）。

---

## 一、首次使用 / 安装引导流程（必须按序完成）

收到用户首次安装、初始化或“帮我配置 inboxmd”的请求时，先运行环境自检：

```bash
python3 scripts/inboxmd_cli.py doctor
```

如果 `config_exists` 为 `false`，按以下 **6 个要点** 一次或分步向用户说明并收集必要信息（不要一次性丢出晦涩术语，用大白话引导）：

1. **下载 Cookie（抖音收藏夹必需）**
   - 提醒用户安装浏览器插件 **「Get cookies.txt LOCALLY」**（Chrome / Edge 商店均可安装）。
   - 登录抖音网页版（`https://www.douyin.com`），点击该插件导出 Netscape 格式的 Cookie 文件（如 `douyin_cookies.txt`），把文件路径告诉你。
   - 若还需要下载 B 站会员/高画质视频，可同样导出 `bilibili_cookies.txt`（B 站公开视频可不提供）。
   - 详细步骤见 [references/setup-guide.md](references/setup-guide.md)。

2. **选择保存文件夹路径**
   - 询问用户：希望把下载的视频和转写后的 Markdown 笔记保存到哪个本地文件夹？（例如 Obsidian 收件箱路径或桌面某个文件夹；默认 `~/.inboxmd/inbox`）。

3. **配置语音转写方式（二选一，或兼容接口）**
   - **方案 A：阿里云千问转写模型（推荐，快且准）**
     - 模型名称：**`qwen-audio-3.1-asr-flash-filetrans`**（阿里云百炼 DashScope 原生异步文件转写，已内置自动分片与轮询，无需部署任何中转服务）。
     - 只需提供阿里云百炼 API Key。
   - **方案 B：本地免费模型（完全免费、离线，速度相对较慢）**
     - 使用 `sherpa-onnx` + 本地 **SenseVoice int8** 模型（约 230MB，纯 CPU 可跑，无 API 费用）。
     - 若用户选择此项，执行 `pip install sherpa-onnx` 并运行：
       ```bash
       python3 scripts/inboxmd_cli.py setup-local-asr
       ```
   - （也支持任意 OpenAI 兼容 `/audio/transcriptions` 接口。）

4. **可选：大模型排版增强（非强制）**
   - 明确告知用户：**大模型排版不是强制的**，不配置也能正常下载视频并输出完整转写文字；但开启后可以自动生成短标题、摘要、要点、流程图和更易读的分段排版，阅读体验更好。
   - 推荐直接选用 **智谱 AI 免费模型 `glm-4-flash`**（接口地址 `https://open.bigmodel.cn/api/paas/v4`），注册即可申请免费 API Key；也支持其他任意 OpenAI 兼容模型。

5. **配置收藏夹与处理策略 + 安装基线说明**
   - 拿到抖音 Cookie 后，先帮用户列出账号里已有的自定义收藏夹，方便挑选：
     ```bash
     python3 scripts/inboxmd_cli.py folders --cookies "<douyin_cookies_path>"
     ```
   - 告知用户：
     - **时间节点**：默认以**安装成功并建立基线的时刻为起点**，此前收藏夹里已经存在的历史视频只会记录基线，**不会**被重复下载或转写；**之后新加入收藏夹的视频**才会自动处理。
     - **多收藏夹分流**：可以配置一个或多个收藏夹，不同收藏夹可指定不同模式：
       - `both`（默认）：下载视频 + 音频转写文字
       - `video_only`：只下载视频，不转写
       - `transcript_only`：只转写文字，不保留视频
     - 示例：`--folder "学习资料:both" --folder "素材收藏:video_only" --folder "纯听干货:transcript_only"`。

6. **写入配置、建立基线并开启定时轮询**
   - 写入配置（按用户选择组装参数）：
     ```bash
     python3 scripts/inboxmd_cli.py init \
       --output-dir "<输出文件夹>" \
       --douyin-cookies "<douyin_cookies.txt路径>" \
       --folder "<收藏夹名:模式>" \
       --poll-minutes 30 \
       --asr-provider dashscope \
       --asr-model qwen-audio-3.1-asr-flash-filetrans \
       --asr-api-key "<百炼Key>" \
       --llm-enabled \
       --llm-base-url https://open.bigmodel.cn/api/paas/v4 \
       --llm-model glm-4-flash \
       --llm-api-key "<智谱Key（可选，不配则改用 --no-llm-enabled）>"
     ```
   - 立即建立安装时间基线（确保只处理此刻之后的新收藏）：
     ```bash
     python3 scripts/inboxmd_cli.py baseline
     ```
   - **配置定时任务（默认每 30 分钟轮询一次）**：
     - 如果当前平台（如 WorkBuddy、桌面 Agent）支持定时任务，主动帮用户创建一个 **每 30 分钟执行一次** 的定时任务，任务指令为运行 `python3 scripts/inboxmd_cli.py sync` 并仅在有新产物或 Cookie 失效时汇报结果。
     - 也明确告知用户：除了自动定时轮询，随时可以**手动说“同步收藏夹”**立刻跑一次。

---

## 二、日常使用命令速查

| 场景 | 执行命令 |
| :--- | :--- |
| 定时 / 手动同步所有收藏夹 | `python3 scripts/inboxmd_cli.py sync` |
| 仅同步某一个收藏夹 | `python3 scripts/inboxmd_cli.py sync --folder "收藏夹名"` |
| 手动处理单条抖音或 B 站链接 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode both` |
| 单条只转文字不留视频 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode transcript_only` |
| 单条只下视频不转文字 | `python3 scripts/inboxmd_cli.py ingest --url "<视频链接>" --mode video_only` |
| 查看当前配置与基线状态 | `python3 scripts/inboxmd_cli.py status` |
| 环境与依赖诊断 | `python3 scripts/inboxmd_cli.py doctor` |

---

## 三、异常恢复与注意事项

- **提示 `NEED_COOKIE` / `COOKIE_MISSING`**：抖音登录态过期了。提醒用户打开抖音网页版确认登录，重新用 **「Get cookies.txt LOCALLY」** 覆盖原 Cookie 文件即可恢复，无需重新建基线。
- **提示缺少 `ffmpeg`**：若系统未装 `ffmpeg`，可引导用户安装系统 ffmpeg，或执行 `pip install imageio-ffmpeg`（脚本会自动识别内置的 ffmpeg 二进制）。
- **单条 B 站链接提示缺少 `yutto`**：仅下载 B 站视频时需要，执行 `pip install yutto` 即可；抖音下载与转写不依赖 `yutto`。
- **平台范围说明**：收藏夹自动轮询当前支持**抖音自定义收藏夹**；单条链接手动处理同时支持**抖音与 B 站**。
- 配置文件完整字段参考 [references/config-schema.md](references/config-schema.md)。
