# `~/.inboxmd/config.json` 配置结构说明

运行 `inboxmd_cli.py init` 后会自动生成配置文件，也可以手动编辑微调：

```json
{
  "installed_at": "2026-12-25T09:30:00+08:00",
  "output_dir": "/path/to/your/inbox",
  "douyin_cookies": "/path/to/douyin_cookies.txt",
  "bilibili_cookies": "",
  "poll_minutes": 30,
  "max_per_round": 5,
  "video_gear": "ai",
  "ai_media_prep": true,
  "folders": [
    { "name": "下载并转写", "mode": "both" },
    { "name": "只存视频", "mode": "video_only" },
    { "name": "只转文字", "mode": "transcript_only" }
  ],
  "asr": {
    "provider": "dashscope",
    "base_url": "https://dashscope.aliyuncs.com",
    "model": "qwen-audio-3.1-asr-flash-filetrans",
    "api_key": "sk-xxxx"
  },
  "llm": {
    "enabled": true,
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "model": "glm-4-flash",
    "api_key": ""
  }
}
```

## 字段说明

- `output_dir`：产物根目录。转写笔记保存到 `视频转写/`，下载的视频保存到 `🎞️媒体库/`。
- `folders[].mode`：
  - `both`：下载视频 + 转写文字（生成 `.md` + 保留 `.mp4` / `-原声.m4a`）
  - `video_only`：只下载视频，跳过转写与大模型调用
  - `transcript_only`：只转写文字，生成 `.md` 后自动清理临时视频
- `asr.provider`：
  - `dashscope`：直连阿里云百炼 `qwen-audio-3.1-asr-flash-filetrans`
  - `local`：使用本地免费 SenseVoice（`sherpa-onnx`），可配 `model_dir` 或 `local_url`
  - `openai`：任意 OpenAI 兼容 `/audio/transcriptions` 接口，可配 `chunk_sec`（默认 `300`）
- `llm.enabled`：设为 `false` 或 `api_key` 为空时自动跳过大模型，直接输出规整分段 Markdown。
