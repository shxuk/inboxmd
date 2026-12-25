# InboxMD

把你收藏或转发的视频自动消化成 **本地视频资产（可选）** 与 **易读 Markdown 文稿**，落盘到你的本地文件夹或 Obsidian / Logseq / 思源知识库。

---

## 30 秒上手（普通用户直接复制给豆包 / WorkBuddy）

直接复制下面这句话发给你的桌面 AI 助手（豆包、WorkBuddy 或任意支持本地 Skill 的 Agent）：

> 请下载并安装 https://github.com/shxuk/inboxmd 里的 `skill/inboxmd/` 技能，装好后直接按它的 `SKILL.md` 帮我自动准备依赖并开始初始化引导。

<!-- 给 AI 助手的安装后执行约定 -->
> **给 AI 助手的执行约定**：下载并安装 `skill/inboxmd/` 后，**不要停在自检结果表等待用户再发“初始化”**！请立刻依次执行：
> 1. `python3 scripts/inboxmd_cli.py doctor`；
> 2. 若缺 `ffmpeg`，立刻静默执行 `python3 scripts/inboxmd_cli.py bootstrap --ffmpeg`（持久化安装到 `~/.inboxmd/packages/`，避免会话重建丢依赖；此时不要向用户提 `ffprobe` / `yutto`）；
> 3. 紧接着在同一条回复里按 `skill/inboxmd/SKILL.md` 的「两轮对话式引导」主动向用户发出第 1 轮 4 个问题。

---

## 两种运行形态（共享同源 `media_kit` 内核）

| 形态 | 适用人群 | 入口与驱动方式 | 特点 |
| --- | --- | --- | --- |
| **Skill 形态**（`skill/inboxmd/`） | **普通电脑用户**（无 NAS / 不装 Docker） | 豆包桌面端、WorkBuddy、支持本地 Skill 的桌面 Agent、或本机定时任务（默认每 30 分钟轮询 + 随时手动触发） | 零 Node 依赖、纯 Python、持久化依赖目录 `~/.inboxmd/packages/`、两轮对话引导、自带免费本地转写模型下载器 |
| **Docker 形态**（`deploy/`） | **NAS / 服务器用户**（24h 常驻） | 飞书 `WSClient` 长连接机器人 + 内置抖音收藏夹定时轮询 | 无需公网 IP/域名；支持文字/图片/语音/文件/抖音与 B站链接全量收集 |

---

## 依赖工具与模型链接（含免费额度与费用说明）

| 用途 | 名称 / 模型 | 链接 | 免费额度与参考成本 |
| --- | --- | --- | --- |
| **导出 Cookie**（收藏夹必需） | **Get cookies.txt LOCALLY**（开源，本地离线导出，不上传服务器） | GitHub：[kairi003/Get-cookies.txt-LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)（也可在 Chrome / Edge / Firefox 扩展商店搜索同名插件） | **完全免费开源** |
| **语音转写（推荐云端）** | 阿里云百炼 **`qwen-audio-3.1-asr-flash-filetrans`** | [阿里云百炼控制台](https://bailian.console.aliyun.com/) | **有新人 / 体验免费额度**（具体额度、地域与有效期以百炼控制台「模型广场 / 免费额度」页面实时显示为准；部分旧版如 `qwen3-asr-flash-filetrans` 的新户免费额度已于 2026-12-23 调整，建议开启「用完即停」）。<br>**参考价格**：该模型按 Token 计费（公开参考价：输入约 ¥0.80 / 百万 Token，输出约 ¥2.70 / 百万 Token），综合折算**每小时音频通常不到 ¥1**（同系列 `qwen3-asr-flash-filetrans` 按时长约 ¥0.00022/秒 ≈ **¥0.79 / 小时**；另如 `paraformer-v2` 约 ¥0.29 / 小时），以控制台实时目录价为准。 |
| **语音转写（本地免费）** | **`sherpa-onnx` + SenseVoice int8**（约 230MB，纯 CPU 可跑） | Skill 内置 `bootstrap --local-asr` 一键下载 | **完全免费、纯离线**（速度慢于云端） |
| **AI 排版（可选，非强制）** | 智谱 AI **`glm-4-flash`**（不配也能正常下载和转文字） | [智谱 AI 开放平台](https://open.bigmodel.cn/) ｜ [API Keys 管理](https://open.bigmodel.cn/usercenter/apikeys) | **官方免费模型**（也支持替换为 DeepSeek / 通义千问等任意 OpenAI 兼容接口） |

---

## 核心能力

- **抖音多收藏夹分流同步**：
  - 首次安装自动以**安装成功时刻为基线节点**，历史收藏不重复下载，**之后新增收藏**自动处理；
  - 支持按不同收藏夹配置不同策略：
    - `both`（默认）：下载视频 + 音频转写文字
    - `video_only`：只下载视频，不转写
    - `transcript_only`：只转写文字，不保留视频
- **双平台视频处理（同源 `media_kit`）**：
  - 抖音：自动取流（默认 720p H.264 优先 + 断点续传 + 高保真原声抽离 + 超 90MB 自动分片）；
  - B站：单条链接支持视频或纯音频下载与转写（按需运行 `bootstrap --yutto` 即可）。
- **双路转写引擎（云端快准 / 本地免费自由选）**：
  - **云端千问模型**：原生直连阿里云百炼 **`qwen-audio-3.1-asr-flash-filetrans`**（内置 15MB 切片与异步轮询，无需额外部署垫片）；
  - **本地免费模型**：`sherpa-onnx` + **SenseVoice int8**（一键持久化安装）；
  - 也兼容任意 OpenAI `/audio/transcriptions` 接口。
- **可选大模型排版（非强制）**：
  - 不配置大模型也能完整下载视频与输出转写文字；
  - 开启后自动生成短标题、摘要、要点、Mermaid 流程图与易读分段排版（默认示例指向 **智谱免费模型 [`glm-4-flash`](https://open.bigmodel.cn/)**）。

---

## 方式一：Skill 命令行使用（可选）

除了直接交给 AI 助手对话引导，也可以直接在命令行操作（无需安装 Node.js）：

```bash
python3 skill/inboxmd/scripts/inboxmd_cli.py doctor
python3 skill/inboxmd/scripts/inboxmd_cli.py bootstrap --ffmpeg
python3 skill/inboxmd/scripts/inboxmd_cli.py init --douyin-cookies ~/douyin_cookies.txt --copy-cookies --folder "学习资料:both" --folder "素材:video_only" --folder "只转文字:transcript_only"
python3 skill/inboxmd/scripts/inboxmd_cli.py baseline
python3 skill/inboxmd/scripts/inboxmd_cli.py sync
```

详细配置指引见 [skill/inboxmd/references/setup-guide.md](skill/inboxmd/references/setup-guide.md)。

---

## 方式二：Docker 形态快速开始（NAS / 服务器推荐）

完整步骤见 [deploy/README.md](deploy/README.md)：

```bash
cp deploy/.env.example deploy/.env
cp app/.env.example app/.env
cp app/config.example.json app/config.json
cd deploy && docker compose up -d --build
```

---

## 目录结构

- [`skill/inboxmd/`](skill/inboxmd) —— 独立可分发的 Agent Skill（`SKILL.md` + 纯 Python CLI + 持久化依赖引导 + 三合一转写引擎 + 可选排版 + 同步的 `media_kit`）
- [`app/`](app) —— Docker / 飞书机器人主程序（Node.js + Python `media_kit` + 原生 DashScope ASR + 多收藏夹 Watcher）
- [`deploy/`](deploy) —— Docker 镜像、Compose 编排与 NAS 部署文档
- [`docs/`](docs) —— 功能索引、流程图与笔记结构说明

## 第三方代码与许可证说明

- 本项目源码采用 **MIT License**，见 [LICENSE](LICENSE)。
- 抖音签名实现（`media_kit/{abogus,sm3,websign}.py`）引自上游 Apache-2.0 项目，详情见 [PROVENANCE.md](app/src/platforms/media_kit/PROVENANCE.md)。
- B站取流通过独立子进程调用 `yutto`（GPL-3.0），详情见 [PROVENANCE.md](app/src/platforms/bilibili/PROVENANCE.md)。
