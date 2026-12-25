"""统一 AI 视频参考资料下载与预处理核心（layman-dashboard 与 kbinbox 同源共用）。

权威源：layman-dashboard/sources/media_kit/
同步镜像：kbinbox/app/src/platforms/media_kit/

使用 tools/sync_media_kit.py 同步并校验 SHA256 一致，勿单侧手改。
"""

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "douyin_core",
    "bilibili_core",
    "media_prep",
    "cli",
]
