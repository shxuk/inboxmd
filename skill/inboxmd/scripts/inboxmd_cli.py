#!/usr/bin/env python3
"""InboxMD Skill 独立 CLI 引擎（零 Node.js 依赖，适用于 WorkBuddy / 豆包桌面端 / 任意 Agent Skills 平台及定时任务）。

核心能力：
- 多收藏夹按模式轮询（抖音自定义收藏夹）：
  - both           下载视频 + 音频转写文字（默认）
  - video_only     只下载视频，不转写
  - transcript_only 只转写文字，不保留视频
- 首次初始化以安装成功时间为基线节点：历史收藏只记录基线不处理，之后新增的收藏自动同步
- 三合一转写引擎：本地免费 SenseVoice（默认，0 Key）/ 阿里云千问 qwen-audio-3.1-asr-flash-filetrans（可选提速）/ OpenAI 兼容接口
- 可选大模型排版（Skill 默认由宿主 AI 就地排版；也支持智谱免费 glm-4-flash 等外部接口供纯 cron 使用）
- 单条链接即时处理（同时支持抖音与 B 站）
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


def default_home() -> Path:
    env_home = os.environ.get("INBOXMD_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".inboxmd").resolve()


def packages_dir() -> Path:
    return default_home() / "packages"


def _inject_persistent_packages() -> None:
    pkg = packages_dir()
    if pkg.is_dir():
        pkg_str = str(pkg)
        if pkg_str not in sys.path:
            sys.path.insert(0, pkg_str)


_inject_persistent_packages()

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))


def _locate_media_kit() -> Path:
    candidates = [
        _HERE,
        _HERE / "media_kit",
        _HERE.parents[2] / "app" / "src" / "platforms" / "media_kit",
    ]
    env_repo = os.environ.get("INBOXMD_REPO", "").strip()
    if env_repo:
        candidates.insert(0, Path(env_repo) / "app" / "src" / "platforms" / "media_kit")
    for c in candidates:
        if (c / "douyin_core.py").is_file():
            return c
    raise RuntimeError("找不到 media_kit 内核文件（douyin_core.py），请确认 Skill 文件完整")


_MEDIA_KIT_DIR = _locate_media_kit()
if str(_MEDIA_KIT_DIR) not in sys.path:
    sys.path.insert(0, str(_MEDIA_KIT_DIR))

import asr_engine  # noqa: E402
import bilibili_core  # noqa: E402
import douyin_core  # noqa: E402
import llm_polish  # noqa: E402
import media_prep  # noqa: E402

TZ = timezone(timedelta(hours=8))
VALID_MODES = ("both", "video_only", "transcript_only")
MODE_LABELS = {
    "both": "下载视频+转写文字",
    "video_only": "只下载视频",
    "transcript_only": "只转写文字",
}
MAX_RETRY = 3
MEDIA_SUBDIR = "🎞️媒体库"
NOTE_SUBDIR = "视频转写"


def default_output_dir() -> Path:
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        return (desktop / "InboxMD").resolve()
    return (Path.home() / "InboxMD").resolve()


def find_yutto() -> str:
    found = shutil.which("yutto")
    if found:
        return found
    pkg = packages_dir()
    for cand in (
        pkg / "bin" / "yutto",
        pkg / "Scripts" / "yutto.exe",
        pkg / "Scripts" / "yutto",
    ):
        if cand.is_file():
            return str(cand)
    return ""


def _pip_install_persistent(packages: list[str]) -> dict:
    pkg_dir = packages_dir()
    pkg_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--target",
        str(pkg_dir),
        *packages,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    _inject_persistent_packages()
    if proc.returncode != 0:
        tail = " / ".join((proc.stderr or proc.stdout or "").splitlines()[-5:])
        return {"ok": False, "packages": packages, "target": str(pkg_dir), "detail": tail}
    return {"ok": True, "packages": packages, "target": str(pkg_dir)}


def _ffmpeg_source() -> tuple[str, str]:
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin and (Path(env_bin).is_file() or shutil.which(env_bin)):
        return env_bin, "env"
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff, "system"
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe, "imageio-ffmpeg"
    except Exception:
        pass
    return "", "none"


def config_path_from(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    env_cfg = os.environ.get("INBOXMD_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().resolve()
    return default_home() / "config.json"


def state_path_for(cfg_path: Path, cfg: dict) -> Path:
    raw = str(cfg.get("state_file") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return cfg_path.parent / "state.json"


def default_model_dir(cfg_path: Path) -> Path:
    return cfg_path.parent / "models" / "sensevoice"


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def normalize_mode(raw: str | None) -> str:
    m = str(raw or "both").strip().lower()
    aliases = {
        "all": "both",
        "download_and_transcribe": "both",
        "video": "video_only",
        "download_only": "video_only",
        "download": "video_only",
        "transcript": "transcript_only",
        "text_only": "transcript_only",
        "asr_only": "transcript_only",
    }
    m = aliases.get(m, m)
    return m if m in VALID_MODES else "both"


def parse_folder_spec(raw: str) -> dict:
    """解析 '收藏夹名' 或 '收藏夹名:mode' 格式。"""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("收藏夹名称不能为空")
    if ":" in text:
        name, mode_part = text.rsplit(":", 1)
        if mode_part.strip().lower() in (*VALID_MODES, "all", "video", "download_only", "download", "transcript", "text_only", "asr_only"):
            return {"name": name.strip(), "mode": normalize_mode(mode_part)}
    return {"name": text, "mode": "both"}


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return kernel32.GetLastError() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _acquire_sync_lock(lock_path: Path, stale_sec: int = 3600) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"pid": os.getpid(), "started_at": now_iso(), "epoch": time.time()},
        ensure_ascii=False,
    ).encode("utf-8")
    for attempt in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            stale = False
            try:
                raw = json.loads(lock_path.read_text(encoding="utf-8"))
                pid = int(raw.get("pid") or 0)
                epoch = float(raw.get("epoch") or 0.0)
                if stale_sec > 0 and (epoch <= 0 or (time.time() - epoch) >= stale_sec):
                    stale = True
                elif not _pid_alive(pid):
                    stale = True
            except FileNotFoundError:
                stale = True
            except Exception:
                stale = True
            if stale and attempt == 0:
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    return False
                continue
            return False
    return False


def _release_sync_lock(lock_path: Path) -> None:
    try:
        raw = json.loads(lock_path.read_text(encoding="utf-8"))
        if int(raw.get("pid") or 0) != os.getpid():
            return
    except FileNotFoundError:
        return
    except Exception:
        return
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def load_config(cfg_path: Path) -> dict:
    if not cfg_path.is_file():
        return {}
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def load_state(st_path: Path) -> dict:
    base = {
        "version": 1,
        "installed_at": "",
        "folderIdsByName": {},
        "folders": {},
        "handledVideos": {},
        "retries": {},
    }
    if not st_path.is_file():
        return base
    try:
        raw = json.loads(st_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k in base:
                if k in raw:
                    base[k] = raw[k]
    except Exception:
        pass
    return base


def safe_name(text: str, fallback: str = "未命名视频") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:60]
    return cleaned or fallback


def unique_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    idx = 2
    while True:
        cand = directory / f"{stem} ({idx}){suffix}"
        if not cand.exists():
            return cand
        idx += 1


def _yaml_scalar(s: str) -> str:
    escaped = str(s).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _extract_tags(desc: str) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"#([\u4e00-\u9fa5A-Za-z0-9_]+)", str(desc or "")):
        t = m.group(1).strip()
        if t and t not in out:
            out.append(t)
    return out


def _build_mermaid(nodes: list[str]) -> str:
    labels = []
    for n in nodes[:6]:
        cleaned = re.sub(r"[\r\n]+", " ", str(n or ""))
        cleaned = re.sub(r"[\"'[\]{}()|`;]", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()[:20]
        if cleaned:
            labels.append(cleaned)
    if len(labels) < 2:
        return ""
    chain = " --> ".join(f'n{i + 1}["{lbl}"]' for i, lbl in enumerate(labels))
    return f"flowchart LR\n  {chain}"


def render_markdown(
    *,
    title: str,
    origin: str,
    url: str,
    author: str,
    desc: str,
    duration: str,
    resolution: str,
    media_rel: str,
    audio_rel: str,
    summary: str,
    points: list[str],
    flow: list[str],
    body: str,
    tags: list[str],
    via: str,
    mode: str,
) -> str:
    captured = now_iso()
    fm = [
        "---",
        f"captured: {captured}",
        "type: 视频",
        f"mode: {mode}",
        f"source: {url}",
    ]
    if author:
        fm.append(f"channel: {_yaml_scalar(author)}")
    if desc and desc != title:
        fm.append(f"desc: {_yaml_scalar(desc)}")
    if media_rel:
        fm.append(f"media: {_yaml_scalar(media_rel)}")
    if audio_rel:
        fm.append(f"audio: {_yaml_scalar(audio_rel)}")
    if duration:
        fm.append(f"duration: {_yaml_scalar(duration)}")
    if resolution:
        fm.append(f"resolution: {_yaml_scalar(resolution)}")
    if via:
        fm.append(f"asr_via: {_yaml_scalar(via)}")
    fm.append(f"tags: [{', '.join(tags)}]" if tags else "tags: []")
    fm.append("---")

    lines = [
        "\n".join(fm),
        "",
        f"# {title}",
        "",
    ]
    if summary:
        lines += [f"> {summary}", ""]
    lines += [
        "## 信息表",
        "",
        "| 项 | 值 |",
        "| --- | --- |",
        f"| 来源 | {origin} |",
        f"| 捕获时间 | {captured} |",
    ]
    if author:
        lines.append(f"| 博主 | {author} |")
    if duration:
        lines.append(f"| 时长 | {duration} |")
    if resolution:
        lines.append(f"| 分辨率 | {resolution} |")
    if media_rel:
        lines.append(f"| 原片 | {media_rel} |")
    if audio_rel:
        lines.append(f"| 原声 | {audio_rel} |")
    lines.append("")

    mermaid = _build_mermaid(flow)
    if mermaid:
        lines += ["## 内容流程", "", "```mermaid", mermaid, "```", ""]
    if points:
        lines += ["## 要点", "", *[f"- {p}" for p in points], ""]
    if body:
        lines += ["## 全文", "", body, ""]
    return "\n".join(lines).rstrip() + "\n"


def detect_platform(url: str) -> str:
    if re.search(r"(b23\.tv|bilibili\.com|^BV[0-9A-Za-z]{10,12}$|^av\d+$)", str(url or ""), re.IGNORECASE):
        return "bilibili"
    return "douyin"


def process_single_video(
    *,
    url: str,
    mode: str,
    cfg: dict,
    cfg_path: Path,
    folder_label: str = "",
    skip_llm: bool = False,
    fetcher=None,
    transcriber=None,
    polisher=None,
) -> dict:
    norm_mode = normalize_mode(mode)
    keep_video = norm_mode in ("both", "video_only")
    do_transcribe = norm_mode in ("both", "transcript_only")
    platform = detect_platform(url)
    out_root = Path(cfg.get("output_dir") or (default_home() / "inbox")).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="inboxmd-item-") as work_str:
        work = Path(work_str)
        if fetcher is not None:
            got = fetcher(url=url, platform=platform, work=work, keep_video=keep_video)
        else:
            got = _default_fetch(url=url, platform=platform, work=work, keep_video=keep_video, cfg=cfg)

        media_file = Path(got["file"])
        audio_file = Path(got["audio_file"]) if got.get("audio_file") else None
        probe = got.get("probe") or {}
        raw_title = str(got.get("title") or "").strip()
        author = str(got.get("author") or "").strip()
        desc = str(got.get("desc") or "").strip()
        vid = str(got.get("id") or "").strip()
        duration = str(probe.get("duration_label") or "")
        resolution = str(probe.get("resolution") or "")

        polished = {"used_llm": False, "title": "", "summary": "", "points": [], "flow": [], "body": ""}
        via = ""
        if do_transcribe:
            src_for_asr = audio_file if (audio_file and audio_file.is_file()) else media_file
            if transcriber is not None:
                tr = transcriber(src_for_asr, cfg.get("asr") or {})
            else:
                tr = asr_engine.transcribe(
                    src_for_asr,
                    cfg.get("asr") or {},
                    default_model_dir=default_model_dir(cfg_path),
                )
            via = str(tr.get("via") or "")
            raw_transcript = str(tr.get("text") or "").strip()
            if skip_llm:
                polished = {
                    "used_llm": False,
                    "title": "",
                    "summary": "",
                    "points": [],
                    "flow": [],
                    "body": llm_polish.fallback_paragraphs(raw_transcript),
                }
            elif polisher is not None:
                polished = polisher(raw_transcript, cfg.get("llm"))
            else:
                polished = llm_polish.polish_transcript(raw_transcript, cfg.get("llm"))

        final_title = (polished.get("title") or raw_title or vid or "未命名视频").strip()
        file_stem = safe_name(final_title, "未命名视频")
        stamp = datetime.now(TZ).strftime("%Y%m%d")

        media_rel = ""
        audio_rel = ""
        saved_video = ""
        if keep_video and media_file.is_file():
            media_dir = out_root / MEDIA_SUBDIR
            ext = media_file.suffix or ".mp4"
            v_dest = unique_path(media_dir, f"{stamp}-{file_stem}{ext}")
            shutil.copy2(media_file, v_dest)
            saved_video = str(v_dest)
            media_rel = f"{MEDIA_SUBDIR}/{v_dest.name}"

            if audio_file and audio_file.is_file() and audio_file.resolve() != media_file.resolve():
                a_dest = unique_path(media_dir, f"{stamp}-{file_stem}-原声{audio_file.suffix or '.m4a'}")
                shutil.copy2(audio_file, a_dest)
                audio_rel = f"{MEDIA_SUBDIR}/{a_dest.name}"

        saved_note = ""
        if do_transcribe:
            origin_base = "B站" if platform == "bilibili" else "抖音"
            origin = f"{origin_base} · {folder_label}" if folder_label else origin_base
            md = render_markdown(
                title=final_title,
                origin=origin,
                url=url,
                author=author,
                desc=desc,
                duration=duration,
                resolution=resolution,
                media_rel=media_rel,
                audio_rel=audio_rel,
                summary=polished.get("summary") or "",
                points=polished.get("points") or [],
                flow=polished.get("flow") or [],
                body=polished.get("body") or "",
                tags=_extract_tags(desc),
                via=via,
                mode=norm_mode,
            )
            note_dir = out_root / NOTE_SUBDIR
            n_dest = unique_path(note_dir, f"{stamp}-{file_stem}.md")
            n_dest.write_text(md, encoding="utf-8")
            saved_note = str(n_dest)

        return {
            "ok": True,
            "platform": platform,
            "id": vid,
            "mode": norm_mode,
            "title": final_title,
            "author": author,
            "video_file": saved_video,
            "note_file": saved_note,
            "asr_via": via,
            "used_llm": bool(polished.get("used_llm")),
            "needs_format": bool(saved_note and not polished.get("used_llm")),
        }


def _default_fetch(*, url: str, platform: str, work: Path, keep_video: bool, cfg: dict) -> dict:
    gear = str(cfg.get("video_gear") or "ai")
    if platform == "bilibili":
        cookie_path = str(cfg.get("bilibili_cookies") or "").strip() or None
        auth = bilibili_core.load_auth(cookie_path)
        meta = bilibili_core.fetch_meta(url, auth)
        ff_bin, _ = _ffmpeg_source()
        if ff_bin:
            os.environ["FFMPEG_BIN"] = ff_bin
        yt_bin = find_yutto()
        if yt_bin:
            os.environ["YUTTO_BIN"] = yt_bin
        dl_mode = "video" if keep_video else "audio"
        out_path = work / ("bilibili.mp4" if dl_mode == "video" else "bilibili.m4a")
        raw_file = bilibili_core.download(url, out_path, auth, mode=dl_mode, gear=gear)
        if keep_video and cfg.get("ai_media_prep", False):
            prep = media_prep.prepare_ai_media(raw_file, out_video=out_path, extract_audio=True, write_meta=False)
        else:
            prep = {
                "file": str(Path(raw_file).resolve()),
                "audio_file": str(Path(raw_file).resolve()) if dl_mode == "audio" else "",
                "probe": media_prep.probe_media(raw_file),
            }
        return {
            "id": meta.get("bvid", ""),
            "title": meta.get("title", ""),
            "author": meta.get("author", ""),
            "desc": meta.get("desc", ""),
            **prep,
        }

    cookie_path = str(cfg.get("douyin_cookies") or "").strip() or None
    cookies = douyin_core.load_cookies(cookie_path)
    aweme_id = douyin_core.resolve_aweme_id(url, cookies)
    if not aweme_id:
        raise douyin_core.DouyinError("DL_FAIL", f"无法识别抖音视频 ID：{url[:120]}")
    detail = douyin_core.fetch_detail(aweme_id, cookies)
    video = detail.get("video") or {}
    play_urls = douyin_core.select_video_urls(video, gear=gear)
    if not play_urls:
        raise douyin_core.DouyinError("NO_VIDEO", "该作品没有可下载视频流（可能是图文笔记）")
    out_path = work / "douyin.mp4"
    raw_file = douyin_core.download(play_urls, out_path, cookies)
    if keep_video and cfg.get("ai_media_prep", False):
        prep = media_prep.prepare_ai_media(raw_file, out_video=out_path, extract_audio=True, write_meta=False)
    else:
        prep = {
            "file": str(Path(raw_file).resolve()),
            "audio_file": "",
            "probe": media_prep.probe_media(raw_file),
        }
    return {
        "id": aweme_id,
        "title": douyin_core.flat(detail.get("desc")),
        "author": douyin_core.flat((detail.get("author") or {}).get("nickname")),
        "desc": douyin_core.flat(detail.get("desc")),
        **prep,
    }


def _list_folder_items(folder_name: str, folder_id: str, cookie_path: str, page_limit: int) -> dict:
    cookies = douyin_core.load_cookies(cookie_path)
    if not douyin_core.has_uifid(cookies):
        raise douyin_core.DouyinError("NEED_COOKIE", "抖音 Cookie 缺失或已过期，请用「Get cookies.txt LOCALLY」重新导出")
    if folder_id:
        folder_info = {"collects_id": folder_id, "name": folder_name, "total_number": 0}
    else:
        folder_info = douyin_core.resolve_collect_folder(folder_name, cookies)
        folder_id = folder_info["collects_id"]
    items = douyin_core.list_collect_videos(folder_id, cookies, page_limit=page_limit, count=20)
    return {"folder": folder_info, "items": items}


def run_sync(
    cfg: dict,
    cfg_path: Path,
    *,
    baseline_only: bool = False,
    folder_filter: str = "",
    skip_llm: bool = False,
    lock_stale_sec: int = 3600,
    list_fn=None,
    process_fn=None,
) -> dict:
    folders_cfg = cfg.get("folders") or []
    if folder_filter:
        folders_cfg = [f for f in folders_cfg if str(f.get("name") or "") == folder_filter]
    if not folders_cfg:
        return {"ok": False, "reason": "NO_FOLDERS", "detail": "尚未配置监听的收藏夹，请先运行 init"}

    cookie_path = str(cfg.get("douyin_cookies") or "").strip()
    if list_fn is None and (not cookie_path or not Path(cookie_path).is_file()):
        return {
            "ok": False,
            "reason": "COOKIE_MISSING",
            "detail": "未找到抖音 Cookie 文件，请用浏览器插件「Get cookies.txt LOCALLY」导出后填入配置",
        }

    st_path = state_path_for(cfg_path, cfg)
    lock_path = st_path.parent / "sync.lock"
    if not _acquire_sync_lock(lock_path, stale_sec=lock_stale_sec):
        return {
            "ok": True,
            "has_new": False,
            "skipped_reason": "already_running",
            "processed": 0,
            "skipped": 0,
            "failed": 0,
            "budget_reached": False,
            "pending_format": [],
            "folders": [],
        }

    try:
        state = load_state(st_path)
        if not state.get("installed_at"):
            state["installed_at"] = now_iso()

        asr_provider = str((cfg.get("asr") or {}).get("provider") or "local").strip().lower()
        default_max = 3 if asr_provider == "local" else 5
        max_per_round = max(1, int(cfg.get("max_per_round") or default_max))
        page_limit = max(1, int(cfg.get("page_limit") or 5))
        baseline_page_limit = max(1, int(cfg.get("baseline_page_limit") or 20))
        if cfg.get("round_budget_sec") is not None:
            budget_sec = max(0, int(cfg.get("round_budget_sec") or 0))
        else:
            budget_sec = 1080 if asr_provider == "local" else 0
        started_mono = time.monotonic()
        budget_reached = False

        lister = list_fn or _list_folder_items
        budget = max_per_round
        folder_reports: list[dict] = []
        pending_format: list[dict] = []
        total_processed = 0
        total_skipped = 0
        total_failed = 0

        for fspec in folders_cfg:
            fname = str(fspec.get("name") or "").strip()
            if not fname:
                continue
            fmode = normalize_mode(fspec.get("mode"))
            cached_id = str(state["folderIdsByName"].get(fname) or "")
            cached_key = f"douyin:{cached_id}" if cached_id else f"douyin:name:{fname}"
            fstate = state["folders"].get(cached_key) or {}
            initialized = bool(fstate.get("initialized"))

            try:
                res = lister(
                    fname,
                    cached_id if initialized else "",
                    cookie_path,
                    baseline_page_limit if (baseline_only or not initialized) else page_limit,
                )
            except douyin_core.DouyinError as exc:
                if exc.reason == "FOLDER_NOT_FOUND" and initialized and cached_id:
                    state["folderIdsByName"].pop(fname, None)
                    try:
                        res = lister(fname, "", cookie_path, baseline_page_limit)
                    except douyin_core.DouyinError as exc2:
                        folder_reports.append({"folder": fname, "mode": fmode, "ok": False, "reason": exc2.reason, "detail": exc2.detail})
                        if exc2.reason == "NEED_COOKIE":
                            break
                        continue
                else:
                    folder_reports.append({"folder": fname, "mode": fmode, "ok": False, "reason": exc.reason, "detail": exc.detail})
                    if exc.reason == "NEED_COOKIE":
                        break
                    continue

            folder_info = res.get("folder") or {}
            fid = str(folder_info.get("collects_id") or cached_id or "")
            real_name = str(folder_info.get("name") or fname)
            fkey = f"douyin:{fid}" if fid else cached_key
            if fid:
                state["folderIdsByName"][fname] = fid

            items = res.get("items") or []
            cur_state = state["folders"].get(fkey) or {}
            stamp = now_iso()

            # 首次或显式 baseline：只记录安装/基线时刻之前的历史收藏，不执行下载转写
            if baseline_only or not cur_state.get("initialized"):
                marked = 0
                for it in items:
                    aid = str(it.get("aweme_id") or "").strip()
                    if not aid:
                        continue
                    vkey = f"douyin:{aid}"
                    if vkey not in state["handledVideos"]:
                        state["handledVideos"][vkey] = {
                            "source": "baseline",
                            "at": stamp,
                            "title": str(it.get("desc") or "")[:120],
                        }
                    marked += 1
                state["folders"][fkey] = {
                    "initialized": True,
                    "baseline_at": stamp,
                    "name": real_name,
                    "mode": fmode,
                    "baselineCount": marked,
                    "lastPollAt": stamp,
                    "lastError": "",
                }
                _atomic_write_json(st_path, state)
                folder_reports.append(
                    {
                        "folder": real_name,
                        "mode": fmode,
                        "mode_label": MODE_LABELS[fmode],
                        "ok": True,
                        "baseline": True,
                        "baseline_count": marked,
                        "baseline_at": stamp,
                    }
                )
                continue

            # 增量同步
            pending = []
            for it in items:
                aid = str(it.get("aweme_id") or "").strip()
                if not aid:
                    continue
                vkey = f"douyin:{aid}"
                if vkey in state["handledVideos"]:
                    continue
                if int((state["retries"].get(vkey) or {}).get("count") or 0) >= MAX_RETRY:
                    continue
                pending.append(it)

            batch = list(reversed(pending))[: max(0, budget)]
            processed_items: list[dict] = []
            skipped = 0
            failed = 0
            cookie_broken = False

            for it in batch:
                if (total_processed + len(processed_items)) > 0 and budget_sec > 0 and (time.monotonic() - started_mono) >= budget_sec:
                    budget_reached = True
                    break

                aid = str(it.get("aweme_id") or "").strip()
                vkey = f"douyin:{aid}"
                if not it.get("is_video", True):
                    state["handledVideos"][vkey] = {
                        "source": "skipped",
                        "at": now_iso(),
                        "title": str(it.get("desc") or "图文笔记")[:120],
                    }
                    skipped += 1
                    continue

                url = str(it.get("url") or f"https://www.douyin.com/video/{aid}")
                try:
                    if process_fn is not None:
                        r = process_fn(url=url, mode=fmode, folder_label=real_name)
                    else:
                        r = process_single_video(
                            url=url,
                            mode=fmode,
                            cfg=cfg,
                            cfg_path=cfg_path,
                            folder_label=real_name,
                            skip_llm=skip_llm,
                        )
                except douyin_core.DouyinError as exc:
                    if exc.reason == "NO_VIDEO":
                        state["handledVideos"][vkey] = {"source": "skipped", "at": now_iso(), "title": str(it.get("desc") or "")[:120]}
                        skipped += 1
                        continue
                    if exc.reason == "NEED_COOKIE":
                        failed += 1
                        cookie_broken = True
                        break
                    prev = int((state["retries"].get(vkey) or {}).get("count") or 0)
                    state["retries"][vkey] = {"count": prev + 1, "reason": exc.reason, "detail": exc.detail, "lastAt": now_iso()}
                    failed += 1
                    continue
                except Exception as exc:
                    prev = int((state["retries"].get(vkey) or {}).get("count") or 0)
                    state["retries"][vkey] = {"count": prev + 1, "reason": "ERROR", "detail": str(exc)[:300], "lastAt": now_iso()}
                    failed += 1
                    continue

                state["handledVideos"][vkey] = {
                    "source": "favorites",
                    "mode": fmode,
                    "at": now_iso(),
                    "file": r.get("note_file") or r.get("video_file") or "",
                    "title": str(r.get("title") or it.get("desc") or "")[:120],
                }
                state["retries"].pop(vkey, None)
                processed_items.append(r)
                if r.get("note_file") and not r.get("used_llm"):
                    pending_format.append(
                        {
                            "note_file": r["note_file"],
                            "title": r.get("title") or "",
                            "author": r.get("author") or "",
                            "mode": r.get("mode") or "",
                            "folder": real_name,
                        }
                    )
                budget = max(0, budget - 1)
                _atomic_write_json(st_path, state)

            cur_state.update({"name": real_name, "mode": fmode, "lastPollAt": now_iso(), "lastError": "NEED_COOKIE" if cookie_broken else ""})
            state["folders"][fkey] = cur_state
            _atomic_write_json(st_path, state)

            total_processed += len(processed_items)
            total_skipped += skipped
            total_failed += failed
            folder_reports.append(
                {
                    "folder": real_name,
                    "mode": fmode,
                    "mode_label": MODE_LABELS[fmode],
                    "ok": not cookie_broken,
                    "processed": len(processed_items),
                    "skipped": skipped,
                    "failed": failed,
                    "items": processed_items,
                }
            )
            if cookie_broken or budget <= 0 or budget_reached:
                break

        return {
            "ok": all(r.get("ok") for r in folder_reports) if folder_reports else True,
            "has_new": total_processed > 0,
            "installed_at": state.get("installed_at"),
            "processed": total_processed,
            "skipped": total_skipped,
            "failed": total_failed,
            "budget_reached": budget_reached,
            "pending_format": pending_format,
            "folders": folder_reports,
        }
    finally:
        _release_sync_lock(lock_path)


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    ffmpeg, ffmpeg_source = _ffmpeg_source()
    ffprobe = shutil.which("ffprobe") or ""
    yutto = find_yutto()
    try:
        import sherpa_onnx  # noqa: F401

        has_sherpa = True
    except ImportError:
        has_sherpa = False

    model_dir = Path((cfg.get("asr") or {}).get("model_dir") or default_model_dir(cfg_path)).expanduser()
    local_model_ok = asr_engine.find_sensevoice_files(model_dir) is not None
    dy_cookie = str(cfg.get("douyin_cookies") or "")
    dy_cookie_ok = bool(dy_cookie and Path(dy_cookie).is_file() and Path(dy_cookie).stat().st_size > 0)

    payload = {
        "ok": True,
        "config_path": str(cfg_path),
        "config_exists": cfg_path.is_file(),
        "default_output_dir": str(default_output_dir()),
        "packages_dir": str(packages_dir()),
        "packages_dir_exists": packages_dir().is_dir(),
        "python": sys.version.split()[0],
        "ffmpeg": ffmpeg or None,
        "ffmpeg_source": ffmpeg_source,
        "ffprobe": ffprobe or None,
        "yutto": yutto or None,
        "sherpa_onnx_installed": has_sherpa,
        "local_sensevoice_ready": local_model_ok,
        "local_model_dir": str(model_dir),
        "douyin_cookie_ready": dy_cookie_ok,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_bootstrap(args: argparse.Namespace) -> int:
    """将运行依赖安装到持久化目录 ~/.inboxmd/packages，避免 Agent 会话重建丢失。"""
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    want_ffmpeg = bool(args.ffmpeg or args.all)
    want_yutto = bool(args.yutto or args.all)
    want_local = bool(args.local_asr or args.all)
    if not (want_ffmpeg or want_yutto or want_local):
        want_ffmpeg = True

    actions: dict = {}
    all_ok = True

    if want_ffmpeg:
        ff_bin, ff_src = _ffmpeg_source()
        if ff_bin:
            actions["ffmpeg"] = {"ok": True, "already_ready": True, "path": ff_bin, "source": ff_src}
        else:
            res = _pip_install_persistent(["imageio-ffmpeg"])
            if res["ok"]:
                new_bin, new_src = _ffmpeg_source()
                res["path"] = new_bin or None
                res["source"] = new_src
                res["ok"] = bool(new_bin)
            actions["ffmpeg"] = res
            all_ok = all_ok and bool(res["ok"])

    if want_yutto:
        yt_bin = find_yutto()
        if yt_bin:
            actions["yutto"] = {"ok": True, "already_ready": True, "path": yt_bin}
        else:
            res = _pip_install_persistent(["yutto"])
            if res["ok"]:
                res["path"] = find_yutto() or None
            actions["yutto"] = res
            all_ok = all_ok and bool(res["ok"])

    if want_local:
        try:
            import sherpa_onnx  # noqa: F401

            sherpa_res = {"ok": True, "already_ready": True}
        except ImportError:
            sherpa_res = _pip_install_persistent(["sherpa-onnx"])
        actions["sherpa_onnx"] = sherpa_res
        all_ok = all_ok and bool(sherpa_res["ok"])
        if sherpa_res["ok"]:
            target = Path((cfg.get("asr") or {}).get("model_dir") or default_model_dir(cfg_path)).expanduser()
            try:
                model_res = asr_engine.download_local_sensevoice(target)
                actions["sensevoice_model"] = model_res
                all_ok = all_ok and bool(model_res.get("ok"))
            except Exception as exc:
                actions["sensevoice_model"] = {"ok": False, "detail": str(exc)}
                all_ok = False

    print(
        json.dumps(
            {
                "ok": all_ok,
                "packages_dir": str(packages_dir()),
                "actions": actions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if all_ok else 1


def _maybe_copy_cookie(src_arg: str, dest_name: str, should_copy: bool, home_dir: Path) -> str:
    if not src_arg:
        return ""
    src = Path(src_arg).expanduser().resolve()
    if not should_copy or not src.is_file():
        return str(src)
    home_dir.mkdir(parents=True, exist_ok=True)
    dest = (home_dir / dest_name).resolve()
    if src != dest:
        shutil.copy2(src, dest)
    return str(dest)


def _cmd_init(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)

    if args.output_dir:
        cfg["output_dir"] = str(Path(args.output_dir).expanduser().resolve())
    elif not cfg.get("output_dir"):
        cfg["output_dir"] = str(default_output_dir())

    if args.douyin_cookies is not None:
        cfg["douyin_cookies"] = _maybe_copy_cookie(
            args.douyin_cookies, "douyin_cookies.txt", bool(args.copy_cookies), cfg_path.parent
        )
    if args.bilibili_cookies is not None:
        cfg["bilibili_cookies"] = _maybe_copy_cookie(
            args.bilibili_cookies, "bilibili_cookies.txt", bool(args.copy_cookies), cfg_path.parent
        )

    if args.poll_minutes is not None:
        cfg["poll_minutes"] = max(1, int(args.poll_minutes))
    else:
        cfg.setdefault("poll_minutes", 30)

    if args.folder:
        cfg["folders"] = [parse_folder_spec(f) for f in args.folder]
    elif not cfg.get("folders"):
        cfg["folders"] = [{"name": "下载", "mode": "both"}]

    asr_cfg = dict(cfg.get("asr") or {})
    if args.asr_provider:
        asr_cfg["provider"] = args.asr_provider
    elif args.asr_api_key and str(asr_cfg.get("provider") or "").lower() != "openai":
        asr_cfg["provider"] = "dashscope"
    else:
        asr_cfg.setdefault("provider", "local")
    if asr_cfg["provider"] == "dashscope":
        asr_cfg["model"] = asr_engine.normalize_dashscope_model(args.asr_model or asr_cfg.get("model"))
        if args.asr_base_url:
            asr_cfg["base_url"] = args.asr_base_url
        elif not asr_cfg.get("base_url"):
            asr_cfg["base_url"] = asr_engine.DASHSCOPE_DEFAULT_BASE
    else:
        if args.asr_model:
            asr_cfg["model"] = args.asr_model
        if args.asr_base_url:
            asr_cfg["base_url"] = args.asr_base_url
    if args.asr_api_key is not None:
        asr_cfg["api_key"] = args.asr_api_key
    if args.local_model_dir:
        asr_cfg["model_dir"] = str(Path(args.local_model_dir).expanduser().resolve())
    elif asr_cfg["provider"] == "local" and not asr_cfg.get("model_dir"):
        asr_cfg["model_dir"] = str(default_model_dir(cfg_path))
    cfg["asr"] = asr_cfg

    llm_cfg = dict(cfg.get("llm") or {})
    if args.llm_enabled is not None:
        llm_cfg["enabled"] = bool(args.llm_enabled)
    elif args.llm_api_key:
        llm_cfg["enabled"] = True
    else:
        llm_cfg.setdefault("enabled", False)
    if args.llm_base_url:
        llm_cfg["base_url"] = args.llm_base_url
    else:
        llm_cfg.setdefault("base_url", llm_polish.ZHIPU_DEFAULT_BASE)
    if args.llm_model:
        llm_cfg["model"] = args.llm_model
    else:
        llm_cfg.setdefault("model", llm_polish.ZHIPU_DEFAULT_MODEL)
    if args.llm_api_key is not None:
        llm_cfg["api_key"] = args.llm_api_key
    cfg["llm"] = llm_cfg

    cfg.setdefault("video_gear", "ai")
    if args.ai_media_prep is not None:
        cfg["ai_media_prep"] = bool(args.ai_media_prep)
    else:
        cfg.setdefault("ai_media_prep", False)
    cfg.setdefault("max_per_round", 3 if asr_cfg["provider"] == "local" else 5)
    if asr_cfg["provider"] == "local":
        cfg.setdefault("round_budget_sec", 1080)
    cfg.setdefault("installed_at", now_iso())

    _atomic_write_json(cfg_path, cfg)
    Path(cfg["output_dir"]).mkdir(parents=True, exist_ok=True)
    out_payload: dict = {
        "ok": True,
        "config_path": str(cfg_path),
        "output_dir": cfg["output_dir"],
        "poll_minutes": cfg["poll_minutes"],
        "folders": cfg["folders"],
        "ai_media_prep": bool(cfg.get("ai_media_prep", False)),
        "max_per_round": cfg["max_per_round"],
        "round_budget_sec": cfg.get("round_budget_sec", 0),
        "asr_provider": cfg["asr"]["provider"],
        "asr_model": cfg["asr"].get("model", ""),
        "llm_enabled": bool(cfg["llm"].get("enabled") and cfg["llm"].get("api_key")),
    }
    rc = 0
    if args.baseline:
        base_res = run_sync(cfg, cfg_path, baseline_only=True)
        out_payload["baseline"] = base_res
        if not base_res.get("ok"):
            out_payload["ok"] = False
            rc = 1
    print(json.dumps(out_payload, ensure_ascii=False, indent=2))
    return rc


def _cmd_folders(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    cookie_path = args.cookies or cfg.get("douyin_cookies") or ""
    try:
        cookies = douyin_core.load_cookies(cookie_path)
        if not douyin_core.has_uifid(cookies):
            raise douyin_core.DouyinError("NEED_COOKIE", "Cookie 缺失或已过期，请用「Get cookies.txt LOCALLY」导出抖音 Cookie")
        folders = douyin_core.list_collect_folders(cookies, page_limit=5, count=20)
        print(json.dumps({"ok": True, "folders": folders}, ensure_ascii=False, indent=2))
        return 0
    except douyin_core.DouyinError as exc:
        print(json.dumps({"ok": False, "reason": exc.reason, "detail": exc.detail}, ensure_ascii=False))
        return 1


def _cmd_baseline(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    res = run_sync(cfg, cfg_path, baseline_only=True, folder_filter=args.folder or "")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_sync(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    res = run_sync(cfg, cfg_path, baseline_only=False, folder_filter=args.folder or "", skip_llm=bool(args.no_llm))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_ingest(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    if args.output_dir:
        cfg["output_dir"] = str(Path(args.output_dir).expanduser().resolve())
    try:
        res = process_single_video(url=args.url, mode=args.mode, cfg=cfg, cfg_path=cfg_path, skip_llm=bool(args.no_llm))
        if res.get("ok") and res.get("id"):
            st_path = state_path_for(cfg_path, cfg)
            st = load_state(st_path)
            st["handledVideos"][f"{res['platform']}:{res['id']}"] = {
                "source": "manual",
                "mode": res["mode"],
                "at": now_iso(),
                "file": res.get("note_file") or res.get("video_file") or "",
                "title": str(res.get("title") or "")[:120],
            }
            _atomic_write_json(st_path, st)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "reason": "INGEST_FAIL", "detail": str(exc)}, ensure_ascii=False))
        return 1


def _cmd_setup_local_asr(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    target = Path(args.model_dir or (cfg.get("asr") or {}).get("model_dir") or default_model_dir(cfg_path)).expanduser()
    try:
        res = asr_engine.download_local_sensevoice(target, custom_url=args.url or "")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "reason": "DOWNLOAD_FAIL", "detail": str(exc)}, ensure_ascii=False))
        return 1


def _cmd_status(args: argparse.Namespace) -> int:
    cfg_path = config_path_from(args.config)
    cfg = load_config(cfg_path)
    st = load_state(state_path_for(cfg_path, cfg))
    asr_cfg = cfg.get("asr") or {}
    llm_cfg = cfg.get("llm") or {}
    payload = {
        "ok": True,
        "config_path": str(cfg_path),
        "installed_at": cfg.get("installed_at") or st.get("installed_at") or "",
        "output_dir": cfg.get("output_dir") or "",
        "poll_minutes": cfg.get("poll_minutes", 30),
        "ai_media_prep": bool(cfg.get("ai_media_prep", False)),
        "max_per_round": cfg.get("max_per_round", 3 if str(asr_cfg.get("provider") or "local").lower() == "local" else 5),
        "round_budget_sec": cfg.get("round_budget_sec", 1080 if str(asr_cfg.get("provider") or "local").lower() == "local" else 0),
        "asr": {
            "provider": asr_cfg.get("provider", "local"),
            "model": asr_cfg.get("model", ""),
            "has_key": bool(asr_cfg.get("api_key")),
        },
        "llm": {
            "enabled": bool(llm_cfg.get("enabled")),
            "model": llm_cfg.get("model", ""),
            "has_key": bool(llm_cfg.get("api_key")),
        },
        "folders": cfg.get("folders") or [],
        "folder_states": st.get("folders") or {},
        "handled_total": len(st.get("handledVideos") or {}),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="InboxMD Skill 独立 CLI（收藏夹定时同步 + 视频下载 + 音频转写）")
    p.add_argument("--config", default=None, help="配置文件路径（默认 ~/.inboxmd/config.json）")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="环境与配置自检")
    p_doc.set_defaults(func=_cmd_doctor)

    p_boot = sub.add_parser("bootstrap", help="将运行依赖持久化安装到 ~/.inboxmd/packages（环境重建不丢）")
    p_boot.add_argument("--ffmpeg", action="store_true", help="安装持久化 imageio-ffmpeg（默认）")
    p_boot.add_argument("--yutto", action="store_true", help="安装 B 站下载器 yutto（按需）")
    p_boot.add_argument("--local-asr", action="store_true", help="安装 sherpa-onnx 并下载免费 SenseVoice 模型")
    p_boot.add_argument("--all", action="store_true", help="安装全部依赖")
    p_boot.set_defaults(func=_cmd_bootstrap)

    p_init = sub.add_parser("init", help="初始化或更新 InboxMD Skill 配置")
    p_init.add_argument("--output-dir", default="", help="视频与 Markdown 保存目录（默认桌面/InboxMD）")
    p_init.add_argument("--douyin-cookies", default=None, help="抖音 Netscape Cookie 文件路径")
    p_init.add_argument("--bilibili-cookies", default=None, help="B站 Netscape Cookie 文件路径（可选）")
    p_init.add_argument("--copy-cookies", action="store_true", help="将 Cookie 文件安全复制一份到 ~/.inboxmd/ 下托管")
    p_init.add_argument("--folder", action="append", help="监听的收藏夹，格式 '名称' 或 '名称:both|video_only|transcript_only'，可多次传入")
    p_init.add_argument("--poll-minutes", type=int, default=None, help="默认轮询间隔（分钟，默认 30）")
    p_init.add_argument("--asr-provider", choices=("dashscope", "local", "openai"), default=None)
    p_init.add_argument("--asr-model", default="")
    p_init.add_argument("--asr-base-url", default="")
    p_init.add_argument("--asr-api-key", default=None)
    p_init.add_argument("--local-model-dir", default="")
    p_init.add_argument("--llm-enabled", action=argparse.BooleanOptionalAction, default=None)
    p_init.add_argument("--llm-base-url", default="")
    p_init.add_argument("--llm-model", default="")
    p_init.add_argument("--llm-api-key", default=None)
    p_init.add_argument("--ai-media-prep", action=argparse.BooleanOptionalAction, default=None, help="是否重编码/抽高保真原声/切分（Skill 默认关闭）")
    p_init.add_argument("--baseline", action="store_true", help="保存配置后立即建立安装时间基线")
    p_init.set_defaults(func=_cmd_init)

    p_fol = sub.add_parser("folders", help="列出当前抖音账号的全部自定义收藏夹")
    p_fol.add_argument("--cookies", default="", help="临时指定抖音 Cookie 文件")
    p_fol.set_defaults(func=_cmd_folders)

    p_base = sub.add_parser("baseline", help="建立安装基线（记录历史收藏，只处理此后新增内容）")
    p_base.add_argument("--folder", default="", help="仅对指定收藏夹建基线")
    p_base.set_defaults(func=_cmd_baseline)

    p_sync = sub.add_parser("sync", help="执行一次收藏夹增量同步（供定时任务或手动触发）")
    p_sync.add_argument("--folder", default="", help="仅同步指定收藏夹")
    p_sync.add_argument("--no-llm", action="store_true", help="跳过外部 LLM 排版，交给宿主 AI 就地排版")
    p_sync.set_defaults(func=_cmd_sync)

    p_ing = sub.add_parser("ingest", help="手动处理单条抖音或 B 站视频链接")
    p_ing.add_argument("--url", required=True, help="抖音或 B 站视频链接")
    p_ing.add_argument("--mode", default="both", choices=VALID_MODES, help="both / video_only / transcript_only")
    p_ing.add_argument("--output-dir", default="", help="临时覆盖保存目录")
    p_ing.add_argument("--no-llm", action="store_true", help="跳过外部 LLM 排版，交给宿主 AI 就地排版")
    p_ing.set_defaults(func=_cmd_ingest)

    p_loc = sub.add_parser("setup-local-asr", help=argparse.SUPPRESS)
    p_loc.add_argument("--model-dir", default="", help="模型存放目录")
    p_loc.add_argument("--url", default="", help="自定义模型压缩包下载链接")
    p_loc.set_defaults(func=_cmd_setup_local_asr)

    p_st = sub.add_parser("status", help="查看当前配置、基线与同步状态")
    p_st.set_defaults(func=_cmd_status)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
