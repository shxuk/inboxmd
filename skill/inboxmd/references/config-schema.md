# `~/.inboxmd/config.json` 配置结构说明

运行 `inboxmd_cli.py init` 后会自动生成配置文件（默认 0 Key 本地免费方案），也可以手动编辑微调：

```json
{
  "installed_at": "2026-12-25T09:30:00+08:00",
  "output_dir": "/path/to/Desktop/InboxMD",
  "douyin_cookies": "/path/to/.inboxmd/douyin_cookies.txt",
  "bilibili_cookies": "",
  "poll_minutes": 30,
  "max_per_round": 3,
  "round_budget_sec": 1080,
  "video_gear": "ai",
  "ai_media_prep": false,
  "folders": [
    { "name": "下载并转写", "mode": "both" },
    { "name": "只存视频", "mode": "video_only" },
    { "name": "只转文字", "mode": "transcript_only" }
  ],
  "asr": {
    "provider": "local",
    "model_dir": "/path/to/.inboxmd/models/sensevoice"
  },
  "llm": {
    "enabled": false,
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "model": "glm-4-flash",
    "api_key": ""
  }
}
```

## 字段说明

- `output_dir`：产物根目录（默认 `~/Desktop/InboxMD`，无桌面目录时回退 `~/InboxMD`）。转写笔记保存到 `视频转写/`，下载的视频保存到 `🎞️媒体库/`。
- `ai_media_prep`：Skill 模式默认 `false`（直接保存原片，不重编码、不额外抽离 `-原声.m4a`）。如需 HEVC→H.264 统一转码、高保真原声抽离与 90MB 自动切分，设为 `true`（或传 `init --ai-media-prep`）。
- `max_per_round`：单轮最多处理的视频数。`local` 模式默认 `3`，云端模式默认 `5`。
- `round_budget_sec`：单轮时间预算（秒）。`local` 模式默认 `1080`（18 分钟），避免 1:1 耗时的本地转写与 30 分钟轮询撞车；设为 `0` 表示不限制。
- `folders[].mode`：
  - `both`：下载视频 + 转写文字（生成 `.md` + 保留原片 `.mp4`）
  - `video_only`：只下载视频，跳过转写与排版
  - `transcript_only`：只转写文字，生成 `.md` 后自动清理临时视频
- `asr.provider`：
  - `local`（默认）：使用本地免费 SenseVoice int8（`sherpa-onnx`），可配 `model_dir` 或外部 `local_url`
  - `dashscope`（推荐提速约 20 倍）：直连阿里云百炼 `qwen-audio-3.1-asr-flash-filetrans`，需配 `api_key`
  - `openai`：任意 OpenAI 兼容 `/audio/transcriptions` 接口，可配 `chunk_sec`（默认 `300`）
- `llm.enabled`：Skill 形态默认 `false`（由宿主 AI 在 `sync --no-llm` 后就地排版）。仅在无宿主 AI 的纯 `cron` 场景设为 `true` 并填写 `api_key`（推荐智谱免费 `glm-4-flash`）。
