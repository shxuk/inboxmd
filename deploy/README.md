# InboxMD 部署指南

一条命令把 InboxMD 跑起来：飞书长连接机器人 + 音视频转写 + AI 排版 + Markdown 收件箱落盘。

## 1. 准备配置文件

```bash
# 1) 宿主机挂载参数（目录、端口、运行用户 UID/GID）
cp deploy/.env.example deploy/.env

# 2) 机器人凭据与 API Key（不要提交到 Git）
cp app/.env.example app/.env

# 3) 模型地址与功能开关（支持热重载）
cp app/config.example.json app/config.json
```

关键环境变量（`app/.env`）：

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 是 | 飞书开放平台自建应用的凭证 |
| `LLM_API_KEY` | 是 | 文本整理与排版模型 Key（对应 `config.json` 的 `llm` 段） |
| `ASR_API_KEY` | 是\* | 语音 / 视频转写模型 Key（对应 `config.json` 的 `asr` 段） |

\* `llm` 与 `asr` 彼此独立，均支持任意 **OpenAI 兼容接口**（如 OpenAI、各类兼容网关或自建服务）。若仅使用本地离线转写（`asr_mode: "local"`），则不需要 `ASR_API_KEY`。

## 2. 准备 Cookie（可选）

- `deploy/douyin_cookies.txt`：Netscape 格式抖音 Cookie（建议提供，避免匿名受限）。
- `deploy/bilibili_cookies.txt`：Netscape 格式 B站 Cookie（公开视频可留空或注释掉 compose 中对应挂载）。

若不使用对应 Cookie 文件，请在 `deploy/docker-compose.yml` 中注释掉相应 volume 挂载行（否则 Docker 会把缺失文件建为空目录）。

## 3. 启动与校验

```bash
cd deploy
docker compose up -d --build
curl http://127.0.0.1:8080/   # 返回 ok 即就绪
```

## 4. 数据持久化与升级

- **笔记收件箱**：挂载在宿主机的 `${INBOX_HOST_DIR:-./data/00_收件箱}`（在 `deploy/.env` 中改为你的 Obsidian Vault 收件箱目录即可）。删除/重建容器不会丢失笔记。
- **日志**：默认保留 `LOG_RETAIN_DAYS` 天（默认 7 天），启动时及每日自动清理。
- **升级**：`git pull` 后在 `deploy/` 执行 `docker compose up -d --build`。

## 5. 关于长音频切片与本地转写

- `asr.chunk_sec` 设为 `0` 表示整文件直发，适合支持大文件或异步转写的接口。若你的 ASR 服务有单文件大小限制（例如 OpenAI Whisper 25MB 限制），可将 `asr.chunk_sec` 设为 `600`（10 分钟）或更小以启用本地自动切片。
- `ASR_TIMEOUT_MS` 控制单次转写请求超时（默认 `900000` ms，即 15 分钟）。
- 若要启用本地离线 SenseVoice 服务作为兜底，参考 `deploy/docker-compose.yml` 中被注释的 `asr-service` 样例，并在 `app/config.json` 中将 `asr_mode` 改为 `"auto"` 或 `"local"`。

## 6. 权限说明

容器默认以 `PUID:PGID`（缺省 `1000:1000`）运行，请确保宿主机上的 `INBOX_HOST_DIR` 对该用户可写。可通过 `id -u` / `id -g` 查看当前用户 UID/GID 并写入 `deploy/.env`。
