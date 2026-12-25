# InboxMD

把你收藏或转发的视频自动消化成 **本地视频资产（可选）** 与 **易读 Markdown 文稿**，落盘到你的本地文件夹或 Obsidian / Logseq / 思源知识库。

---

## 30 秒上手（0 API Key，普通用户直接复制给豆包 / WorkBuddy）

直接复制下面这句话发给你的桌面 AI 助手（豆包、WorkBuddy 或任意支持本地 Skill 的 Agent）：

> 请下载并安装 https://github.com/shxuk/inboxmd 里的 `skill/inboxmd/` 技能，装好后直接按它的 `SKILL.md` 帮我自动准备依赖并开始初始化引导。

<!-- 给 AI 助手的安装后执行约定 -->
> **给 AI 助手的执行约定**：下载并安装 `skill/inboxmd/` 后，**不要停在自检结果表等待用户再发“初始化”**，也**不要向用户索要任何 API Key**！请立刻依次执行：
> 1. `python3 scripts/inboxmd_cli.py doctor`；
> 2. 若缺 `ffmpeg`，立刻静默执行 `python3 scripts/inboxmd_cli.py bootstrap --ffmpeg`（持久化安装到 `~/.inboxmd/packages/`，此时**不要**提前下载 230MB 本地模型，也不要提 `ffprobe` / `yutto`）；
> 3. 紧接着在同一条回复里按 `skill/inboxmd/SKILL.md` 的「极简两轮引导」，第 1 轮**只向用户索要抖音 Cookie**（选完收藏夹确认需要转写后，再按需运行 `bootstrap --local-asr`）。

---

## 两种运行形态（共享同源 `media_kit` 内核）

| 形态 | 适用人群 | 入口与驱动方式 | 特点 |
| --- | --- | --- | --- |
| **Skill 形态**（`skill/inboxmd/`） | **普通电脑用户**（无 NAS / 不装 Docker） | 豆包桌面端、WorkBuddy、支持本地 Skill 的桌面 Agent、或本机定时任务（默认每 30 分钟轮询 + 随时手动触发） | **默认 0 API Key 冷启动**、零 Node 依赖、纯 Python、本地免费转写 + 宿主 AI 就地排版、`sync.lock` 防撞车锁、持久化依赖目录 `~/.inboxmd/packages/` |
| **Docker 形态**（`deploy/`） | **NAS / 服务器用户**（24h 常驻） | 飞书 `WSClient` 长连接机器人 + 内置抖音收藏夹定时轮询 | 无需公网 IP/域名；支持文字/图片/语音/文件/抖音与 B站链接全量收集 |

---

## 依赖工具与模型链接（含免费额度与费用说明）

| 用途 | 名称 / 模型 | 链接 | 免费额度与参考成本 |
| --- | --- | --- | --- |
| **导出 Cookie**（收藏夹唯一必做） | **Get cookies.txt LOCALLY**（开源，本地离线导出，不上传服务器） | GitHub：[kairi003/Get-cookies.txt-LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)（也可在 Chrome / Edge / Firefox 扩展商店搜索同名插件） | **完全免费开源** |
| **语音转写（Skill 默认，0 Key）** | **`sherpa-onnx` + SenseVoice int8**（约 230MB，纯 CPU 可跑，优先走 `hf-mirror.com` 镜像） | Skill 内置 `bootstrap --local-asr` 按需一键下载 | **完全免费、纯离线**；实测**视频多少分钟，转写差不多就需要多长时间** |
| **语音转写（可选提速约 20 倍）** | 阿里云百炼 **`qwen-audio-3.1-asr-flash-filetrans`** | [阿里云百炼控制台](https://bailian.console.aliyun.com/) | **速度差不多能快 20 倍**。有新人 / 体验免费额度（以百炼控制台实时显示为准；部分旧版如 `qwen3-asr-flash-filetrans` 的新户免费额度已于 2026-12-23 调整，建议开启「用完即停」）。<br>**参考价格**：按 Token 计费（公开参考价：输入约 ¥0.80 / 百万 Token，输出约 ¥2.70 / 百万 Token），综合折算**每小时音频通常不到 ¥1**（同系列 `qwen3-asr-flash-filetrans` 约 ¥0.79 / 小时）。 |
| **AI 排版（Docker / 纯 cron 可选）** | 智谱 AI **`glm-4-flash`**（Skill 形态默认直接用宿主 AI 排版，无需配置） | [智谱 AI 开放平台](https://open.bigmodel.cn/) ｜ [API Keys 管理](https://open.bigmodel.cn/usercenter/apikeys) | **官方免费模型**（也支持替换为 DeepSeek / 通义千问等任意 OpenAI 兼容接口） |

---

## 核心能力

- **0 Key 极简闭环（Skill 模式）**：
  - 给 1 个 Cookie → 选收藏夹与模式 → 默认每 30 分钟轮询（内置 `sync.lock` 防撞车锁与本地模式 18 分钟单轮预算）；
  - 默认直接保存原片 `.mp4`（不重编码、不额外吐出 `-原声.m4a`），转写后由宿主 AI 通过 `sync --no-llm` 的 `pending_format` 就地排版；空轮询静默退出不打扰。
- **抖音多收藏夹分流同步**：
  - 首次安装自动以**安装成功时刻为基线节点**，历史收藏不重复下载，**之后新增收藏**自动处理；
  - 支持按不同收藏夹配置不同策略：
    - `both`（默认）：下载视频 + 音频转写文字
    - `video_only`：只下载视频，不转写
    - `transcript_only`：只转写文字，不保留视频
- **双平台视频处理（同源 `media_kit`）**：
  - 抖音：自动取流（默认 720p H.264 优先 + 断点续传）；
  - B站：单条链接支持视频或纯音频下载与转写（按需运行 `bootstrap --yutto` 即可）。
- **双路转写引擎（默认免费离线 / 可选 20 倍提速）**：
  - **本地免费模型（Skill 默认）**：`sherpa-onnx` + **SenseVoice int8**（国内镜像优先，视频多少分钟大约需要多长时间）；
  - **云端千问模型（可选提速）**：原生直连阿里云百炼 **`qwen-audio-3.1-asr-flash-filetrans`**（快约 20 倍，内置 15MB 切片与异步轮询，无需部署垫片）；
  - 也兼容任意 OpenAI `/audio/transcriptions` 接口。

---

## 方式一：Skill 命令行使用（可选）

除了直接交给 AI 助手对话引导，也可以直接在命令行操作（无需安装 Node.js）：

```bash
python3 skill/inboxmd/scripts/inboxmd_cli.py doctor
python3 skill/inboxmd/scripts/inboxmd_cli.py bootstrap --ffmpeg --local-asr
python3 skill/inboxmd/scripts/inboxmd_cli.py init --douyin-cookies ~/douyin_cookies.txt --copy-cookies --folder "学习资料:both" --folder "素材:video_only" --folder "只转文字:transcript_only" --baseline
python3 skill/inboxmd/scripts/inboxmd_cli.py sync --no-llm
```

> 后续若嫌本地慢，随时一行切换阿里云千问：
> `python3 skill/inboxmd/scripts/inboxmd_cli.py init --asr-provider dashscope --asr-api-key "sk-你的百炼Key"`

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

- [`skill/inboxmd/`](skill/inboxmd) —— 独立可分发的 Agent Skill（`SKILL.md` + 纯 Python CLI + 持久化依赖引导 + 默认 0 Key 本地转写 + 可选百炼/智谱 + 同步的 `media_kit`）
- [`app/`](app) —— Docker / 飞书机器人主程序（Node.js + Python `media_kit` + 原生 DashScope ASR + 多收藏夹 Watcher）
- [`deploy/`](deploy) —— Docker 镜像、Compose 编排与 NAS 部署文档
- [`docs/`](docs) —— 功能索引、流程图与笔记结构说明

## 第三方代码与许可证说明

- 本项目源码采用 **MIT License**，见 [LICENSE](LICENSE)。
- 抖音签名实现（`media_kit/{abogus,sm3,websign}.py`）引自上游 Apache-2.0 项目，详情见 [PROVENANCE.md](app/src/platforms/media_kit/PROVENANCE.md)。
- B站取流通过独立子进程调用 `yutto`（GPL-3.0），详情见 [PROVENANCE.md](app/src/platforms/bilibili/PROVENANCE.md)。
