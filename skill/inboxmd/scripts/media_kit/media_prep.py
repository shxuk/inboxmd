#!/usr/bin/env python3
"""AI 参考资料标准化加工流水线（双项目同源共用）。

解决四大核心问题：
1. 编码兼容：非 H.264（如抖音常见 HEVC/ByteVC1）或非 AAC 自动转码为 H.264 (yuv420p) + AAC；
2. 分辨率适中：短边 > 1080 时转码等比缩放到短边 720p，避免无谓超大体积；
3. 高保真参考音轨：从原片无损拷贝/重编码 44.1kHz+ 双声道 .m4a，绝不与 ASR 16kHz 单声道混用；
4. Antigravity 100MB 上限：超过 max_mb（默认 90MB）自动无损切分为多个 .mp4 片段，并写 .meta.json 清单。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path

FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE_BIN", "ffprobe")
TZ = timezone(timedelta(hours=8))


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


def _resolve_ffprobe() -> str:
    env_bin = os.environ.get("FFPROBE_BIN", "").strip()
    if env_bin and (Path(env_bin).is_file() or shutil.which(env_bin)):
        return env_bin
    found = shutil.which("ffprobe")
    return found or ""

DEFAULT_MAX_MB = 90.0
DEFAULT_TARGET_CLIP_MB = 55.0
MIN_CLIP_SEC = 60
MAX_CLIP_SEC = 300


class PrepError(Exception):
    pass


def _parse_fps(rate_str: object) -> float:
    s = str(rate_str or "").strip()
    if not s or s in ("0/0", "0"):
        return 0.0
    if "/" in s:
        num, den = s.split("/", 1)
        try:
            n, d = float(num), float(den)
            return round(n / d, 2) if d > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(s), 2)
    except ValueError:
        return 0.0


def _fmt_duration(sec: float) -> str:
    total = max(0, int(round(sec or 0)))
    return f"{total // 60}:{total % 60:02d}" if total > 0 else ""


def _probe_via_ffmpeg(p: Path) -> dict:
    """无 ffprobe 时（如仅安装了 imageio-ffmpeg）用 ffmpeg -i 解析基础音视频信息。"""
    ffmpeg_bin = _resolve_ffmpeg()
    try:
        proc = subprocess.run([ffmpeg_bin, "-hide_banner", "-i", str(p)], capture_output=True, text=True, timeout=45)
        text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    except Exception:
        return {}
    if not text.strip():
        return {}

    duration_sec = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m_dur:
        duration_sec = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    has_video = False
    video_codec = ""
    width = 0
    height = 0
    fps = 0.0
    m_v = re.search(r"Stream\s+#\d+:\d+.*?Video:\s*([A-Za-z0-9_]+)(.*)", text)
    if m_v:
        has_video = True
        video_codec = m_v.group(1).lower()
        tail = m_v.group(2)
        m_res = re.search(r"\b(\d{2,5})x(\d{2,5})\b", tail)
        if m_res:
            width, height = int(m_res.group(1)), int(m_res.group(2))
        m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", tail)
        if m_fps:
            fps = round(float(m_fps.group(1)), 2)

    has_audio = False
    audio_codec = ""
    sample_rate = 0
    channels = 0
    audio_bitrate = 0
    m_a = re.search(r"Stream\s+#\d+:\d+.*?Audio:\s*([A-Za-z0-9_]+)(.*)", text)
    if m_a:
        has_audio = True
        audio_codec = m_a.group(1).lower()
        tail = m_a.group(2)
        m_sr = re.search(r"(\d+)\s*Hz", tail)
        if m_sr:
            sample_rate = int(m_sr.group(1))
        if re.search(r"\bmono\b", tail):
            channels = 1
        elif re.search(r"\bstereo\b", tail):
            channels = 2
        else:
            m_ch = re.search(r"(\d+(?:\.\d+)?)\s*channels", tail)
            if m_ch:
                channels = int(float(m_ch.group(1)))
        m_br = re.search(r"(\d+)\s*kb/s", tail)
        if m_br:
            audio_bitrate = int(m_br.group(1)) * 1000

    size_bytes = p.stat().st_size
    short_side = min(width, height) if width > 0 and height > 0 else max(width, height)
    return {
        "duration_sec": round(duration_sec, 2),
        "duration_label": _fmt_duration(duration_sec),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "has_video": has_video,
        "has_audio": has_audio,
        "video_codec": video_codec,
        "width": width,
        "height": height,
        "short_side": short_side,
        "resolution": f"{width}x{height}" if width > 0 and height > 0 else "",
        "fps": fps,
        "audio_codec": audio_codec,
        "audio_sample_rate": sample_rate,
        "audio_channels": channels,
        "audio_bitrate": audio_bitrate,
    }


def probe_media(media_path: str | Path) -> dict:
    """用 ffprobe 读取完整音视频技术参数；无 ffprobe 时自动退回 ffmpeg -i 解析。"""
    p = Path(media_path)
    if not p.is_file():
        return {}
    ffprobe_bin = _resolve_ffprobe()
    if not ffprobe_bin:
        return _probe_via_ffmpeg(p)
    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except Exception:
        return _probe_via_ffmpeg(p)
    if proc.returncode != 0 or not proc.stdout:
        return _probe_via_ffmpeg(p)
    try:
        raw = json.loads(proc.stdout)
    except ValueError:
        return _probe_via_ffmpeg(p)

    streams = raw.get("streams") or []
    fmt = raw.get("format") or {}
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_sec = 0.0
    try:
        duration_sec = float(fmt.get("duration") or (v or {}).get("duration") or (a or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration_sec = 0.0

    size_bytes = p.stat().st_size
    width = int((v or {}).get("width") or 0)
    height = int((v or {}).get("height") or 0)
    short_side = min(width, height) if width > 0 and height > 0 else max(width, height)

    sample_rate = 0
    try:
        sample_rate = int((a or {}).get("sample_rate") or 0)
    except (TypeError, ValueError):
        sample_rate = 0

    audio_bitrate = 0
    try:
        audio_bitrate = int((a or {}).get("bit_rate") or 0)
    except (TypeError, ValueError):
        audio_bitrate = 0

    return {
        "duration_sec": round(duration_sec, 2),
        "duration_label": _fmt_duration(duration_sec),
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "has_video": v is not None,
        "has_audio": a is not None,
        "video_codec": str((v or {}).get("codec_name") or "").lower(),
        "width": width,
        "height": height,
        "short_side": short_side,
        "resolution": f"{width}x{height}" if width > 0 and height > 0 else "",
        "fps": _parse_fps((v or {}).get("r_frame_rate") or (v or {}).get("avg_frame_rate")),
        "audio_codec": str((a or {}).get("codec_name") or "").lower(),
        "audio_sample_rate": sample_rate,
        "audio_channels": int((a or {}).get("channels") or 0),
        "audio_bitrate": audio_bitrate,
    }


def needs_transcode(info: dict, *, max_short_side: int = 1080) -> bool:
    """判定是否需要转码为标准 H.264 + AAC。"""
    if not info:
        return False
    if info.get("has_video"):
        if info.get("video_codec") != "h264":
            return True
        short = int(info.get("short_side") or 0)
        if short > max_short_side:
            return True
    if info.get("has_audio") and info.get("audio_codec") != "aac":
        return True
    return False


def transcode_to_ai_mp4(
    src: str | Path,
    dst: str | Path,
    info: dict | None = None,
    *,
    target_short_side: int = 720,
    timeout: int = 1800,
) -> Path:
    """转码为高兼容 H.264 (yuv420p) + AAC mp4，短边超过 target_short_side 时等比缩放。"""
    src_p = Path(src)
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    probe = info or probe_media(src_p)
    tmp_p = dst_p.with_name(f".{dst_p.stem}.ai-tmp.mp4")
    tmp_p.unlink(missing_ok=True)

    cmd = [_resolve_ffmpeg(), "-y", "-i", str(src_p)]

    if probe.get("has_video"):
        w = int(probe.get("width") or 0)
        h = int(probe.get("height") or 0)
        short = int(probe.get("short_side") or 0)
        if short > target_short_side and w > 0 and h > 0:
            if w <= h:
                scale_expr = f"scale={target_short_side}:-2"
            else:
                scale_expr = f"scale=-2:{target_short_side}"
            cmd += ["-vf", scale_expr]
        cmd += [
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-movflags",
            "+faststart",
        ]
    else:
        cmd += ["-vn"]

    if probe.get("has_audio"):
        if probe.get("audio_codec") == "aac" and int(probe.get("audio_sample_rate") or 0) >= 44100:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k"]

    cmd.append(str(tmp_p))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not tmp_p.is_file() or tmp_p.stat().st_size == 0:
        tmp_p.unlink(missing_ok=True)
        tail = " / ".join((proc.stderr or "").splitlines()[-3:])
        raise PrepError(f"ffmpeg 转码失败：{tail}")

    os.replace(tmp_p, dst_p)
    return dst_p


def extract_hiq_audio(
    media_path: str | Path,
    out_audio_path: str | Path,
    info: dict | None = None,
    *,
    timeout: int = 600,
) -> Path | None:
    """提取高保真参考音轨（源为 >=44.1kHz AAC 时无损 copy，否则转 44.1kHz 双声道 192k AAC）。"""
    src_p = Path(media_path)
    out_p = Path(out_audio_path)
    probe = info or probe_media(src_p)
    if not probe.get("has_audio"):
        return None

    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_p.with_name(f".{out_p.stem}.hiq-tmp.m4a")
    tmp_p.unlink(missing_ok=True)

    can_copy = (
        probe.get("audio_codec") == "aac"
        and int(probe.get("audio_sample_rate") or 0) >= 44100
        and int(probe.get("audio_channels") or 0) >= 2
    )
    cmd = [_resolve_ffmpeg(), "-y", "-i", str(src_p), "-vn"]
    if can_copy:
        cmd += ["-c:a", "copy"]
    else:
        cmd += ["-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k"]
    cmd.append(str(tmp_p))

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not tmp_p.is_file() or tmp_p.stat().st_size == 0:
        tmp_p.unlink(missing_ok=True)
        tail = " / ".join((proc.stderr or "").splitlines()[-3:])
        raise PrepError(f"提取高保真音轨失败：{tail}")

    os.replace(tmp_p, out_p)
    return out_p


def _segment_video(video_path: Path, out_dir: Path, seg_sec: int, pattern: str = "part-%03d.mp4") -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        _resolve_ffmpeg(),
        "-y",
        "-i",
        str(video_path),
        "-c",
        "copy",
        "-map",
        "0",
        "-f",
        "segment",
        "-segment_time",
        str(max(1, int(seg_sec))),
        "-reset_timestamps",
        "1",
        str(out_dir / pattern),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        tail = " / ".join((proc.stderr or "").splitlines()[-3:])
        raise PrepError(f"视频分片失败：{tail}")
    prefix = pattern.split("%", 1)[0]
    return sorted(p for p in out_dir.glob(f"{prefix}*.mp4") if p.is_file() and p.stat().st_size > 0)


def split_for_ai(
    video_path: str | Path,
    clips_dir: str | Path,
    info: dict | None = None,
    *,
    max_mb: float = DEFAULT_MAX_MB,
    target_clip_mb: float = DEFAULT_TARGET_CLIP_MB,
) -> list[dict]:
    """若主视频体积 > max_mb，按无损关键帧切分为多个 <= max_mb 的 mp4 片段。"""
    src_p = Path(video_path)
    probe = info or probe_media(src_p)
    if not probe.get("has_video"):
        return []

    max_bytes = int(max_mb * 1024 * 1024)
    size_bytes = src_p.stat().st_size
    if size_bytes <= max_bytes:
        return []

    duration = float(probe.get("duration_sec") or 0)
    if duration <= 0:
        return []

    out_dir = Path(clips_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    bytes_per_sec = max(1.0, size_bytes / duration)
    est_sec = int((target_clip_mb * 1024 * 1024) / bytes_per_sec)
    seg_sec = max(MIN_CLIP_SEC, min(MAX_CLIP_SEC, est_sec))
    # 测试或极高码率视频时允许比 60s 更短，确保每片尽量落在 max_mb 以内
    if est_sec < MIN_CLIP_SEC:
        seg_sec = max(1, est_sec)

    raw_parts = _segment_video(src_p, out_dir, seg_sec)
    # 极端关键帧稀疏导致单片仍超限时，缩小一半时长再切一次
    final_parts: list[Path] = []
    for part in raw_parts:
        if part.stat().st_size > max_bytes and seg_sec > 2:
            sub_dir = out_dir / f".sub-{part.stem}"
            sub_parts = _segment_video(part, sub_dir, max(1, seg_sec // 2), pattern="sub-%03d.mp4")
            if len(sub_parts) > 1:
                part.unlink(missing_ok=True)
                for sp in sub_parts:
                    dest = out_dir / f"{part.stem}-{sp.name}"
                    os.replace(sp, dest)
                    final_parts.append(dest)
                shutil.rmtree(sub_dir, ignore_errors=True)
                continue
            shutil.rmtree(sub_dir, ignore_errors=True)
        final_parts.append(part)

    # 统一连续重命名为 part-001.mp4 ...
    clips: list[dict] = []
    temp_renamed: list[Path] = []
    for idx, p in enumerate(sorted(final_parts), start=1):
        tmp = out_dir / f".ren-{idx:03d}.mp4"
        os.replace(p, tmp)
        temp_renamed.append(tmp)

    cursor = 0.0
    for idx, tmp in enumerate(temp_renamed, start=1):
        final = out_dir / f"part-{idx:03d}.mp4"
        os.replace(tmp, final)
        pinfo = probe_media(final)
        dur = float(pinfo.get("duration_sec") or 0)
        clips.append({
            "index": idx,
            "file": str(final.resolve()),
            "name": final.name,
            "size_bytes": final.stat().st_size,
            "size_mb": round(final.stat().st_size / (1024 * 1024), 2),
            "duration_sec": round(dur, 2),
            "start_sec": round(cursor, 2),
            "end_sec": round(cursor + dur, 2),
        })
        cursor += dur
    return clips


def default_audio_path(video_path: Path) -> Path:
    stem = video_path.stem
    if stem.endswith("-副本"):
        stem = stem[: -len("-副本")]
    return video_path.with_name(f"{stem}-原声.m4a")


def prepare_ai_media(
    src_video: str | Path,
    *,
    out_video: str | Path | None = None,
    extract_audio: bool = True,
    audio_path: str | Path | None = None,
    clips_dir: str | Path | None = None,
    meta_path: str | Path | None = None,
    extra_meta: dict | None = None,
    max_mb: float = DEFAULT_MAX_MB,
    target_clip_mb: float = DEFAULT_TARGET_CLIP_MB,
    transcode: bool = True,
    write_meta: bool = True,
) -> dict:
    """对已下载的视频执行 AI 参考资料标准化处理，返回完整产物信息字典。"""
    src_p = Path(src_video)
    dst_p = Path(out_video) if out_video else src_p
    info_before = probe_media(src_p)
    transcoded = False

    if transcode and needs_transcode(info_before):
        transcode_to_ai_mp4(src_p, dst_p, info_before, target_short_side=720)
        if dst_p != src_p and src_p.exists():
            src_p.unlink(missing_ok=True)
        transcoded = True
    elif dst_p != src_p:
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_p, dst_p)

    info_after = probe_media(dst_p) if transcoded or dst_p != src_p else info_before

    audio_file_str = ""
    if extract_audio and info_after.get("has_audio"):
        a_target = Path(audio_path) if audio_path else default_audio_path(dst_p)
        if a_target.resolve() != dst_p.resolve():
            extracted = extract_hiq_audio(dst_p, a_target, info_after)
            if extracted:
                audio_file_str = str(extracted.resolve())
        else:
            audio_file_str = str(dst_p.resolve())

    c_dir = Path(clips_dir) if clips_dir else dst_p.with_name(f"{dst_p.stem}.clips")
    clips = split_for_ai(dst_p, c_dir, info_after, max_mb=max_mb, target_clip_mb=target_clip_mb)

    meta_out = Path(meta_path) if meta_path else dst_p.with_name(f"{dst_p.stem}.meta.json")
    manifest = {
        "ai_ready": True,
        "prepared_at": datetime.now(TZ).isoformat(),
        "transcoded": transcoded,
        "max_mb": max_mb,
        "video_file": str(dst_p.resolve()),
        "audio_file": audio_file_str,
        "clips_dir": str(c_dir.resolve()) if clips else "",
        "clips": clips,
        "probe_before": info_before,
        "probe": info_after,
        "source": extra_meta or {},
    }
    if write_meta:
        meta_out.parent.mkdir(parents=True, exist_ok=True)
        tmp = meta_out.with_name(f".{meta_out.name}.tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, meta_out)

    return {
        "ok": True,
        "file": str(dst_p.resolve()),
        "audio_file": audio_file_str,
        "clips_dir": str(c_dir.resolve()) if clips else "",
        "clips": clips,
        "meta_file": str(meta_out.resolve()) if write_meta else "",
        "probe": info_after,
        "transcoded": transcoded,
        "ai_ready": True,
    }
