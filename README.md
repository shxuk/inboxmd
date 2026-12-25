# InboxMD

把你在飞书里随手丢进去的碎片——**文字、图片、语音、文件、抖音 / B站视频链接**——自动转写、提炼要点并精排成易读的 **Markdown**，落盘到你的本地知识库（Obsidian / Logseq / 思源等）收件箱。

基于飞书 `WSClient` 长连接，**无需公网 IP、无需域名、无需内网穿透**。

## 特性

- **多类型统一收集**：文字速记、图片 OCR、语音转写、文件归档、抖音与 B站视频链接。
- **视频链接自动消化**：
  - 抖音：自动取流、抽音频、可选抽关键帧与画面增强；
  - B站：仅下载纯音频（`.m4a`），省空间且更快。
- **双路 AI 处理（LLM + ASR 彻底解耦）**：
  - 任意 **OpenAI 兼容接口** 的文本模型负责短标题、摘要、要点、Mermaid 流程图与 **全文易读排版**（标点断句、意群分段、加粗、列表及 ASR 错字校对留痕）；
  - 任意 **OpenAI 兼容 `/audio/transcriptions`** 语音模型负责转写（也支持接入本地 SenseVoice 作为兜底或纯离线运行）。
- **配置热重载**：开关与参数放在 `app/config.json`，修改即生效。
- **干净可控**：MIT 许可，所有笔记直接以标准 Markdown + YAML Frontmatter 存在你自己的目录里。

## 目录结构

- [`app/`](app) —— 主程序（Node.js + 飞书长连接机器人 + Python 取流侧车）
- [`deploy/`](deploy) —— Docker 镜像、Compose 编排与部署说明
- [`docs/`](docs) —— 功能索引、流程图与笔记结构说明

## 快速开始（本地运行）

前置要求：Node.js >= 18；如需处理音视频，还需安装 `ffmpeg`、`python3` 与 `yutto`（推荐使用下方的 Docker 部署，依赖已内置）。

```bash
cd app
npm install                         # 安装依赖
cp .env.example .env                # 填入飞书凭据与 LLM / ASR API Key
cp config.example.json config.json  # 按需调整开关与模型地址（支持热重载）
npm start
```

健康检查：`http://127.0.0.1:${HEALTH_PORT}`（默认 `8080`）。

## Docker 一键部署

见 [deploy/README.md](deploy/README.md)。适合部署在 NAS、轻量云服务器或个人电脑（Docker Desktop）上。

## 第三方代码与许可证说明

- 本项目源码采用 **MIT License**，见 [LICENSE](LICENSE)。
- 抖音签名实现（`app/src/platforms/douyin/{abogus,sm3,websign}.py`）引自上游 Apache-2.0 项目，详情见 [PROVENANCE.md](app/src/platforms/douyin/PROVENANCE.md)。
- B站取流在镜像内通过独立子进程调用 `yutto`（GPL-3.0），详情见 [PROVENANCE.md](app/src/platforms/bilibili/PROVENANCE.md)。
