# InboxMD

把你收藏或转发的视频自动消化成 **本地视频资产（可选）** 与 **易读 Markdown 文稿**，落盘到你的本地文件夹或 Obsidian / Logseq / 思源知识库。

提供 **两种运行形态**，共享同一套取流与转写内核（`media_kit`）：

| 形态 | 适用人群 | 入口与驱动方式 | 特点 |
| --- | --- | --- | --- |
| **Skill 形态**（`skill/inboxmd/`） | **普通电脑用户**（无 NAS / 不装 Docker） | WorkBuddy、支持本地 Skill 的桌面 Agent、或本机定时任务（默认每 30 分钟轮询 + 随时手动触发） | 零 Node 依赖、纯 Python、首次安装一步步对话引导、自带本地免费转写模型下载器 |
| **Docker 形态**（`deploy/`） | **NAS / 服务器用户**（24h 常驻） | 飞书 `WSClient` 长连接机器人 + 内置抖音收藏夹定时轮询 | 无需公网 IP/域名；支持文字/图片/语音/文件/抖音与 B站链接全量收集 |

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
  - B站：单条链接支持视频或纯音频下载与转写。
- **双路转写引擎（付费快 / 免费离线自由选）**：
  - **云端千问模型（推荐，快且准）**：原生直连阿里云百炼 **`qwen-audio-3.1-asr-flash-filetrans`**（内置 15MB 切片与异步轮询，无需额外部署垫片）；
  - **本地免费模型（完全免费、纯离线，速度较慢）**：`sherpa-onnx` + **SenseVoice int8**（约 230MB，纯 CPU 可跑，Skill 内置一键下载）；
  - 也兼容任意 OpenAI `/audio/transcriptions` 接口。
- **可选大模型排版（非强制）**：
  - 不配置大模型也能完整下载视频与输出转写文字；
  - 开启后自动生成短标题、摘要、要点、Mermaid 流程图与易读分段排版（默认示例指向 **智谱免费模型 `glm-4-flash`**，也支持任意 OpenAI 兼容接口）。

---

## 方式一：Skill 形态快速开始（普通用户推荐）

直接将 [`skill/inboxmd/`](skill/inboxmd) 放入你的 Agent Skills 目录（如 WorkBuddy、桌面 Agent 等），首次使用时对助手说「帮我初始化 inboxmd」，助手会按 [SKILL.md](skill/inboxmd/SKILL.md) 引导你完成：

1. 使用浏览器插件 **「Get cookies.txt LOCALLY」** 导出抖音 Cookie；
2. 选择视频与文稿保存目录；
3. 选择转写方式（阿里云 `qwen-audio-3.1-asr-flash-filetrans` 或免费本地 SenseVoice 模型）；
4. 可选配置大模型排版（如智谱免费 `glm-4-flash`）；
5. 选择收藏夹与各自模式（`both` / `video_only` / `transcript_only`），建立安装基线并开启默认 30 分钟定时轮询。

也可以直接在命令行使用（无需安装 Node.js）：

```bash
python3 skill/inboxmd/scripts/inboxmd_cli.py doctor
python3 skill/inboxmd/scripts/inboxmd_cli.py init --output-dir ~/InboxMD --douyin-cookies ~/douyin_cookies.txt --folder "学习资料:both" --folder "素材:video_only" --folder "只转文字:transcript_only"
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

- [`skill/inboxmd/`](skill/inboxmd) —— 独立可分发的 Agent Skill（`SKILL.md` + 纯 Python CLI + 三合一转写引擎 + 可选排版 + 同步的 `media_kit`）
- [`app/`](app) —— Docker / 飞书机器人主程序（Node.js + Python `media_kit` + 原生 DashScope ASR + 多收藏夹 Watcher）
- [`deploy/`](deploy) —— Docker 镜像、Compose 编排与 NAS 部署文档
- [`docs/`](docs) —— 功能索引、流程图与笔记结构说明

## 第三方代码与许可证说明

- 本项目源码采用 **MIT License**，见 [LICENSE](LICENSE)。
- 抖音签名实现（`media_kit/{abogus,sm3,websign}.py`）引自上游 Apache-2.0 项目，详情见 [PROVENANCE.md](app/src/platforms/media_kit/PROVENANCE.md)。
- B站取流通过独立子进程调用 `yutto`（GPL-3.0），详情见 [PROVENANCE.md](app/src/platforms/bilibili/PROVENANCE.md)。
