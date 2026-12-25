# InboxMD Skill 新手配置与进阶指引

## 1. 用「Get cookies.txt LOCALLY」导出 Cookie（唯一必做）

1. 在 Chrome / Edge / Firefox 扩展商店搜索安装 **Get cookies.txt LOCALLY**（作者 `kairi003`，开源仓库：[github.com/kairi003/Get-cookies.txt-LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)，纯本地离线导出，不上传服务器）。
2. 打开浏览器登录 [抖音网页版](https://www.douyin.com/)，刷新首页确认处于已登录状态。
3. 点击浏览器右上角插件图标 → **Export**，把生成的 `www.douyin.com_cookies.txt` 直接**拖进聊天框**（或保存后把路径发给助手）。
4. 如需下载 B 站大会员或高画质视频，可用同样方式导出 `bilibili_cookies.txt`（公开视频可跳过）。

> 后续同步若提示 Cookie 过期，只需重新登录网页版导出并覆盖即可，已记录的历史基线和去重清单不会丢失。

---

## 2. 默认 0 Key 方案：本地免费转写 + 宿主 AI 排版

- **默认转写引擎**：`sherpa-onnx` + **SenseVoice int8**（中英日韩粤，约 230MB，纯 CPU 可跑，**完全免费、纯离线、无需 API Key**）。
- **耗时预期**：实测**视频多少分钟，转写差不多就需要多长时间**（因此默认每轮最多处理 3 条、单轮时间预算 18 分钟，并带 `sync.lock` 防撞车锁）。
- **国内下载加速**：一键安装命令默认优先走 `hf-mirror.com` 镜像，`github.com` 兜底，单次读超时 45 秒卡住即切源：
  ```bash
  python3 scripts/inboxmd_cli.py bootstrap --local-asr
  ```
- **文稿排版**：在豆包桌面端、WorkBuddy 等宿主 Agent 内运行时，定时任务执行 `sync --no-llm`，有新笔记时由**宿主 AI 自身模型**直接润色排版并补齐摘要与要点，**不需要额外申请智谱或其他大模型 API Key**。

---

## 3. 嫌本地慢？一键切到阿里云百炼（快约 20 倍）

如果日常收藏视频较长或数量较多，可以随时升级为云端异步转写：

- **模型名**：`qwen-audio-3.1-asr-flash-filetrans`（CLI 已内置固化，注意不是 `-transcription`）
- **接口**：阿里云百炼 DashScope 原生异步转写接口（已内置自动分片与轮询，无需部署任何垫片）
- **获取 Key**：登录 [阿里云百炼控制台](https://bailian.console.aliyun.com/) → API-KEY 管理 → 创建 API Key。
- **速度与费用**：实测相比本地 CPU 模型**速度差不多能快 20 倍**。百炼对部分模型/新开通账号提供限时免费额度（以控制台「免费额度」页面实时显示为准，建议开启「免费额度用完即停」；注：旧版 `qwen3-asr-flash-filetrans` 的新户免费额度已于 2026-12-23 调整）。`qwen-audio-3.1-asr-flash-filetrans` 按 Token 计费（公开参考价：输入约 ¥0.80 / 百万 Token，输出约 ¥2.70 / 百万 Token），综合折算**每小时音频通常不到 ¥1**（同系列 `qwen3-asr-flash-filetrans` 约 ¥0.79 / 小时）。
- **一行切换命令**（保留已有收藏夹与历史基线）：
  ```bash
  python3 scripts/inboxmd_cli.py init --asr-provider dashscope --asr-api-key "sk-你的百炼Key"
  ```

---

## 4. 进阶与纯无宿主 cron 场景

### 可选外部大模型排版（仅在没有宿主 AI 的纯定时任务脚本场景需要）

如果不通过豆包 / WorkBuddy 跑，而是直接用系统 `cron` / Windows 任务计划调用 `sync`，可以在 `config.json` 中开启外部大模型排版（否则自动输出整洁分段纯文本）：

- **免费推荐：智谱 AI `glm-4-flash`**
  - Base URL：`https://open.bigmodel.cn/api/paas/v4`
  - Model：`glm-4-flash`
  - 官网：[智谱 AI 开放平台](https://open.bigmodel.cn/) ｜ [API Keys 管理](https://open.bigmodel.cn/usercenter/apikeys)（注册即可创建免费 API Key）。
- 也可替换为任意 OpenAI 兼容接口（DeepSeek、通义千问、OpenAI 等）。

### 媒体加工开关与定时轮询

- **`ai_media_prep`（默认 `false`）**：Skill 形态默认直接保存抖音原片 `.mp4`，不做重编码、不额外抽离 `-原声.m4a`（更省 CPU 与磁盘）。如有 90MB 切分 / H.264 统一转码需求，可传 `init --ai-media-prep` 开启。
- **防撞车锁与单轮预算**：`sync` 会在 `~/.inboxmd/sync.lock` 记录当前运行 PID，若上一轮尚未结束，本轮直接返回 `skipped_reason: "already_running"` 安全跳过；本地模式默认 `round_budget_sec: 1080`（18 分钟），处理完当前条若超预算则留待下轮继续。
- **持久化依赖目录**：`bootstrap` 会把依赖装进 `~/.inboxmd/packages/`，即使平台重建临时 Python 运行环境也不会丢依赖。
- **macOS / Linux（cron）**：
  ```cron
  */30 * * * * python3 /你的路径/skill/inboxmd/scripts/inboxmd_cli.py sync >> ~/.inboxmd/sync.log 2>&1
  ```
- **Windows（任务计划程序）**：新建每 30 分钟触发一次的任务，程序填 `python`，参数填 `你的路径\skill\inboxmd\scripts\inboxmd_cli.py sync`。
