# InboxMD Skill 新手配置指引

## 1. 用「Get cookies.txt LOCALLY」导出 Cookie

1. 在 Chrome 或 Edge 扩展商店搜索并安装 **Get cookies.txt LOCALLY**（注意认准 LOCALLY，本地离线导出，不上传服务器）。
2. 打开浏览器登录 [抖音网页版](https://www.douyin.com/)，刷新首页确认处于已登录状态。
3. 点击浏览器右上角插件图标 → **Export**，把生成的 `www.douyin.com_cookies.txt` 直接**拖进聊天框**（或保存后把路径发给助手）。
4. 如需下载 B 站大会员或高画质视频，可用同样方式导出 `bilibili_cookies.txt`（公开视频可跳过）。

> 后续同步若提示 Cookie 过期，只需重新登录网页版导出并覆盖即可，已记录的历史基线和去重清单不会丢失。

---

## 2. 配置语音转写能力（二选一）

### 方案 A：阿里云千问模型（推荐，快且准）

- **模型名**：`qwen-audio-3.1-asr-flash-filetrans`（CLI 已内置固化，注意不是 `-transcription`）
- **接口**：阿里云百炼 DashScope 原生异步转写接口（已内置自动分片与轮询，无需部署任何垫片）
- **获取 Key**：登录 [阿里云百炼控制台](https://bailian.console.aliyun.com/) → API-KEY 管理 → 创建 API Key。

### 方案 B：本地免费模型（完全免费，离线，速度偏慢）

- **模型**：`sherpa-onnx` + **SenseVoice int8**（中英日韩粤，约 230MB，纯 CPU 可跑）
- **一键持久化安装**（依赖装进 `~/.inboxmd/packages/`，环境重建不丢）：
  ```bash
  python3 scripts/inboxmd_cli.py bootstrap --local-asr
  ```

---

## 3. 可选：配置大模型排版（非强制）

不配大模型也能正常下载视频和输出完整文字（自动按自然句长分段）。开启后可提炼短标题、摘要、核心要点、流程图并做口语排版和 ASR 错字校对：

- **免费推荐：智谱 AI `glm-4-flash`**
  - Base URL：`https://open.bigmodel.cn/api/paas/v4`
  - Model：`glm-4-flash`
  - 前往 [智谱开放平台](https://open.bigmodel.cn/) 注册即可创建免费 API Key。
- 也可替换为任意 OpenAI 兼容接口（DeepSeek、通义千问、OpenAI 等）。

---

## 4. 持久化依赖目录与 30 分钟定时轮询

- **持久化依赖**：运行 `python3 scripts/inboxmd_cli.py bootstrap` 会自动把 `imageio-ffmpeg`（无 `ffprobe` 时自动用 `ffmpeg -i` 兜底探测）装进 `~/.inboxmd/packages/`，即使豆包等平台重建临时 Python 运行环境也不会丢依赖。
- **WorkBuddy / 桌面 Agent 定时任务**：助手在初始化收尾时会自动引导创建每 30 分钟执行一次 `sync` 的定时任务。
- **macOS / Linux（cron）**：
  ```cron
  */30 * * * * python3 /你的路径/skill/inboxmd/scripts/inboxmd_cli.py sync >> ~/.inboxmd/sync.log 2>&1
  ```
- **Windows（任务计划程序）**：新建每 30 分钟触发一次的任务，程序填 `python`，参数填 `你的路径\skill\inboxmd\scripts\inboxmd_cli.py sync`。
