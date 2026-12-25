#!/usr/bin/env python3
"""B站统一取流核心（双项目同源共用，基于 yutto）。

默认 mode="video"：下载 720P H.264/AVC 优先 + 高音质 AAC 音画合一 mp4；
保留 mode="audio"：只下 m4a 音频（兼容历史轻量转写场景）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

YUTTO = os.environ.get("YUTTO_BIN", "yutto")
FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")


def _resolve_ffmpeg() -> str:
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin and (Path(env_bin).is_file() or shutil.which(env_bin)):
        return env_bin
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return FFMPEG


def _resolve_yutto() -> str:
    env_bin = os.environ.get("YUTTO_BIN", "").strip()
    if env_bin and (Path(env_bin).is_file() or shutil.which(env_bin)):
        return env_bin
    found = shutil.which("yutto")
    return found or YUTTO

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
VIEW_API = "https://api.bilibili.com/x/web-interface/view"
VIEW_TIMEOUT = 8
BV_RE = re.compile(r"BV[0-9A-Za-z]{10,12}")
AV_RE = re.compile(r"(?:/video/)?av(\d+)", re.IGNORECASE)

YUTTO_TIMEOUT = int(os.environ.get("YUTTO_TIMEOUT_SEC", "540"))

MEDIA_EXT = {".mp4", ".mkv", ".mov", ".m4a", ".m4s", ".aac", ".mp3", ".flac"}
VIDEO_EXT = {".mp4", ".mkv", ".mov"}

LOGIN_HINTS = ("需要登录", "登录后", "大会员", "充电专属", "权限不足", "没有权限", "账号未登录", "-101")
GONE_HINTS = ("不存在", "已删除", "不可见", "无 data 域", "啥都木有", "地区限制", "该稿件")
NET_HINTS = ("403", "412", "风控", "请求失败", "网络", "timed out", "timeout", "连接")


class FetchError(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def load_auth(path: str | None) -> str:
    """Netscape cookie 文件 -> `SESSDATA=..; bili_jct=..`（仅挑 bilibili 域）。"""
    if not path:
        return ""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""

    if "\t" not in text:
        return text.strip()

    primary: dict[str, str] = {}
    secondary: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain = parts[0].lstrip(".")
        if domain.endswith("bilibili.com"):
            primary[parts[5]] = parts[6]
        elif "bilibili" in domain:
            secondary[parts[5]] = parts[6]

    jar = primary if "SESSDATA" in primary else (secondary if "SESSDATA" in secondary else primary or secondary)
    return "; ".join(f"{name}={value}" for name, value in jar.items())


def classify(text: str) -> str:
    lowered = text.lower()
    if any(h in text for h in LOGIN_HINTS):
        return "NEED_COOKIE"
    if any(h in text for h in GONE_HINTS):
        return "NO_VIDEO"
    if any(h.lower() in lowered for h in NET_HINTS):
        return "DL_NET"
    return "DL_FAIL"


def flat(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def resolve_ids(url: str, auth: str) -> tuple[str, str]:
    found = BV_RE.search(url)
    if found:
        return found.group(0), ""
    found = AV_RE.search(url)
    if found:
        return "", found.group(1)

    headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    if auth:
        headers["Cookie"] = auth
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=VIEW_TIMEOUT) as response:
            final = response.geturl()
            body = response.read(65536).decode("utf-8", "ignore")
    except Exception:
        return "", ""

    for text in (final, body):
        found = BV_RE.search(text)
        if found:
            return found.group(0), ""
        found = AV_RE.search(text)
        if found:
            return "", found.group(1)
    return "", ""


def fetch_meta(url: str, auth: str) -> dict:
    bvid, aid = resolve_ids(url, auth)
    if not bvid and not aid:
        return {}

    params = {"bvid": bvid} if bvid else {"aid": aid}
    headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    if auth:
        headers["Cookie"] = auth
    try:
        request = urllib.request.Request(f"{VIEW_API}?{urllib.parse.urlencode(params)}", headers=headers)
        with urllib.request.urlopen(request, timeout=VIEW_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", "ignore"))
    except Exception:
        return {}

    if payload.get("code") != 0:
        return {}
    data = payload.get("data") or {}
    owner = data.get("owner") or {}
    return {
        "bvid": bvid or data.get("bvid") or "",
        "title": flat(data.get("title")),
        "author": flat(owner.get("name")),
        "desc": flat(data.get("desc")),
    }


def pick_media(out_path: Path, subpath: str, *, prefer_video: bool = False) -> Path | None:
    if out_path.is_file() and out_path.stat().st_size > 0:
        return out_path
    candidates = [
        p
        for p in out_path.parent.glob(f"{subpath}*")
        if p.is_file() and p.suffix.lower() in MEDIA_EXT and p.stat().st_size > 0
    ]
    if not candidates:
        return None
    if prefer_video:
        videos = [p for p in candidates if p.suffix.lower() in VIDEO_EXT]
        if videos:
            return max(videos, key=lambda p: p.stat().st_size)
    return max(candidates, key=lambda p: p.stat().st_size)


def _quality_for_gear(gear: str) -> str:
    g = str(gear or "ai").strip().lower()
    if g in ("1080p", "highest"):
        return "80"
    if g == "lowest":
        return "32"
    return "64"  # 720P


def _build_cmd(
    url: str,
    out_path: Path,
    subpath: str,
    auth: str,
    *,
    mode: str,
    video_quality: str,
    audio_quality: str,
    use_vcodec_pref: bool,
) -> list[str]:
    cmd = [_resolve_yutto(), url, "-w"]
    if mode == "audio":
        cmd += [
            "--audio-only",
            "-aq",
            "30232",
            "--output-format-audio-only",
            "m4a",
        ]
    else:
        cmd += [
            "-q",
            video_quality,
            "-aq",
            audio_quality,
            "--output-format",
            "mp4",
        ]
        if use_vcodec_pref:
            cmd += [
                "--vcodec",
                "avc:copy",
                "--download-vcodec-priority",
                "avc,hevc,av1",
            ]
    cmd += [
        "--no-danmaku",
        "--no-subtitle",
        "--no-cover",
        "--no-progress",
        "--no-color",
        "-d",
        str(out_path.parent),
        "-tp",
        subpath,
        "--ffmpeg-path",
        _resolve_ffmpeg(),
    ]
    if auth:
        cmd += ["--auth", auth]
    return cmd


def _run_yutto(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=YUTTO_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise FetchError("DL_TIMEOUT", f"yutto 超过 {YUTTO_TIMEOUT}s 还没下完")
    log = f"{proc.stdout}\n{proc.stderr}".strip()
    return proc.returncode, log


def download(
    url: str,
    out_path: Path,
    auth: str,
    *,
    mode: str = "video",
    gear: str = "ai",
    video_quality: str | None = None,
    audio_quality: str = "30280",
) -> str:
    """用 yutto 下载 B站视频（默认 720P H.264 优先 + 高音质 AAC）或仅音频。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subpath = out_path.stem or "bilibili"
    out_path.unlink(missing_ok=True)

    run_mode = "audio" if str(mode or "video").strip().lower() == "audio" else "video"
    vq = video_quality or _quality_for_gear(gear)

    cmd = _build_cmd(
        url,
        out_path,
        subpath,
        auth,
        mode=run_mode,
        video_quality=vq,
        audio_quality=audio_quality,
        use_vcodec_pref=True,
    )
    rc, log = _run_yutto(cmd)

    # 若指定编码优先级导致失败（非登录/删除类明确错误），去掉编码限制自动降级重试一次
    if rc != 0 and run_mode == "video" and classify(log) not in ("NEED_COOKIE", "NO_VIDEO"):
        fallback_cmd = _build_cmd(
            url,
            out_path,
            subpath,
            auth,
            mode=run_mode,
            video_quality=vq,
            audio_quality=audio_quality,
            use_vcodec_pref=False,
        )
        rc, log = _run_yutto(fallback_cmd)

    if rc != 0:
        raise FetchError(classify(log), log[-1500:] or f"yutto 退出码 {rc}")

    found = pick_media(out_path, subpath, prefer_video=(run_mode == "video"))
    if not found:
        raise FetchError("DL_FAIL", f"yutto 报告成功但没留下媒体文件：{log[-800:]}")
    return str(found.resolve())
