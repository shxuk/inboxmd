# InboxMD Docker 部署指南（NAS / 云服务器 24h 常驻形态）

适合拥有 NAS、软路由或轻量服务器的用户：飞书长连接机器人 + 抖音多收藏夹定时轮询 + 音视频转写 + 可选 AI 排版 + 本地收件箱落盘。

> 如果你没有 24 小时开机的设备，建议使用本仓库的 **Skill 形态**（见 [skill/inboxmd/SKILL.md](../skill/inboxmd/SKILL.md)），直接在 WorkBuddy 或支持本地 Skill 的桌面 Agent 里按 30 分钟定时轮询或手动运行。

## 1. 准备配置文件

```bash
cp deploy/.env.example deploy/.env
cp app/.env.example app/.env
cp app/config.example.json app/config.json
```

关键环境变量（`app/.env`）：

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 是 | 飞书开放平台自建应用的凭证 |
| `ASR_API_KEY` | 条件必填 | 默认直连阿里云百炼 `qwen-audio-3.1-asr-flash-filetrans`（无需额外垫片）；若改为本地免费 SenseVoice（`asr_mode: "local"`）则可留空 |
| `LLM_API_KEY` | **可选** | 不填也能正常下载与转写；填了可启用摘要、要点、流程图与易读排版（默认示例指向智谱免费模型 `glm-4-flash`） |

## 2. 准备 Cookie（收藏夹轮询与抖音下载必需）

使用浏览器插件 **「Get cookies.txt LOCALLY」** 导出 Netscape 格式 Cookie：

- `deploy/douyin_cookies.txt`：抖音网页版 Cookie（监听抖音收藏夹与下载必需）。
- `deploy/bilibili_cookies.txt`：B站 Cookie（可选；公开视频可跳过并注释掉 `docker-compose.yml` 对应挂载行）。

## 3. 配置多收藏夹策略（`app/config.json`）

```json
"douyin_favorites": {
  "enabled": true,
  "poll_minutes": 30,
  "folders": [
    { "name": "下载并转写", "mode": "both" },
    { "name": "只存视频", "mode": "video_only" },
    { "name": "只转文字", "mode": "transcript_only" }
  ]
}
```

- 首次启动会自动对配置的收藏夹建立**时间基线**，历史已收藏视频只记入 `deploy/state/state.json` 不重复处理，**此后新加入收藏夹的视频**才会自动下载/转写。
- 也可在飞书里向机器人发送 `同步收藏` 随时手动触发一次。

## 4. 启动与校验

```bash
cd deploy
docker compose up -d --build
curl http://127.0.0.1:8080/   # 返回 ok 即就绪
```

## 5. 数据持久化与权限

- 笔记与媒体库挂载在 `${INBOX_HOST_DIR:-./data/00_收件箱}`；去重与收藏夹基线状态挂载在 `deploy/state`。
- 容器以 `PUID:PGID`（默认 `1000:1000`）运行，请确保宿主机目录对该用户可写。
