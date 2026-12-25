# InboxMD Skill 新手配置指引

## 1. 用「Get cookies.txt LOCALLY」导出 Cookie

1. 在 Chrome 或 Edge 扩展商店搜索并安装 **Get cookies.txt LOCALLY**（注意认准 LOCALLY，本地离线导出，不上传服务器）。
2. 打开浏览器登录 [抖音网页版](https://www.douyin.com/)，随便刷新一下首页确认已处于登录状态。
3. 点击浏览器右上角插件图标，点击 **Export**，将生成的 `www.douyin.com_cookies.txt` 保存到一个固定路径（例如 `~/.inboxmd/douyin_cookies.txt` 或 `D:\inboxmd\douyin_cookies.txt`）。
4. 如需同时下载 B 站大会员或高画质视频，可登录 [B站](https://www.bilibili.com/) 后用同样方式导出 `bilibili_cookies.txt`（公开视频可跳过）。

> 当后续同步提示 Cookie 过期时，只需重新登录网页版并用插件覆盖同一个 `.txt` 文件即可，历史基线和已去重记录不会丢失。

---

## 2. 配置语音转写能力（二选一）

### 方案 A：阿里云千问模型（推荐，快且准）

- **模型名**：`qwen-audio-3.1-asr-flash-filetrans`
- **接口**：阿里云百炼 DashScope 原生异步转写接口（InboxMD 已内置直连与自动切片，无需部署额外服务）
- **获取 Key**：登录 [阿里云百炼控制台](https://bailian.console.aliyun.com/) → API-KEY 管理 → 创建 API Key。

### 方案 B：本地免费模型（完全免费，离线，速度较慢）

- **模型**：`sherpa-onnx` + **SenseVoice int8**（多语种中英日韩粤，模型体积约 230MB，纯 CPU 即可运行）
- **安装步骤**：
  ```bash
  pip install sherpa-onnx
  python3 scripts/inboxmd_cli.py setup-local-asr
  ```
- **提示**：本地模型在普通笔记本 CPU 上转写速度慢于云端，但完全免费且音视频数据不出本机。

---

## 3. 可选：配置大模型排版（非强制）

不配大模型完全不影响下载视频和音频转文字（会直接按自然句长分段输出整洁 Markdown）。如果希望自动提炼短标题、摘要、核心要点、流程图并做口语排版和 ASR 错字校对，推荐开启：

- **免费推荐：智谱 AI `glm-4-flash`**
  - Base URL：`https://open.bigmodel.cn/api/paas/v4`
  - Model：`glm-4-flash`
  - 前往 [智谱开放平台](https://open.bigmodel.cn/) 注册后即可创建免费可用的 API Key。
- 也支持替换为任意 OpenAI 兼容接口（DeepSeek、通义千问、OpenAI 等）。

---

## 4. 在不同平台配置 30 分钟定时轮询

- **WorkBuddy / 支持定时任务的桌面 Agent**：直接对助手说「帮我建一个每 30 分钟运行一次的定时任务，执行 InboxMD 收藏夹同步」。
- **macOS / Linux（cron）**：
  ```cron
  */30 * * * * python3 /你的路径/skill/inboxmd/scripts/inboxmd_cli.py sync >> ~/.inboxmd/sync.log 2>&1
  ```
- **Windows（任务计划程序）**：新建每 30 分钟触发一次的任务，程序填 `python`，参数填 `你的路径\skill\inboxmd\scripts\inboxmd_cli.py sync`。
