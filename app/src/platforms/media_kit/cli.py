#!/usr/bin/env python3
"""统一 AI 视频参考资料取流与预处理 CLI（layman-dashboard 与 kbinbox 共用入口）。

子命令：
  fetch   按链接/ID 下载抖音或 B站视频（默认 720p H.264 优先 + 高音质 AAC + AI 标准化后处理）
  prepare 对本地已有视频执行 AI 标准化后处理（转 H.264+AAC / 抽高保真原声 / 超 90MB 自动分片 / 写 meta.json）

stdout 最后一行恒为单行 JSON，兼容 kbinbox Node 侧车契约：
  成功 {"ok": true, "platform": "...", "id": "...", "aweme_id": "...", "bvid": "...",
        "title": "...", "author": "...", "desc": "...", "file": "...",
        "audio_file": "...", "clips": [...], "meta_file": "...", "probe": {...},
        "transcoded": false, "ai_ready": true}
  失败 {"ok": false, "reason": "NEED_COOKIE|NO_VIDEO|DL_TIMEOUT|DL_NET|DL_FAIL", "detail": "..."}
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from . import bilibili_core, douyin_core, media_prep  # noqa: E402
except ImportError:
    import bilibili_core  # noqa: E402
    import douyin_core  # noqa: E402
    import media_prep  # noqa: E402

_BILI_HINT = re.compile(r"(b23\.tv|bilibili\.com|^BV[0-9A-Za-z]{10,12}$|^av\d+$)", re.IGNORECASE)
_DOUYIN_HINT = re.compile(r"(douyin\.com|iesdouyin\.com|^\d{5,}$)", re.IGNORECASE)


def detect_platform(url: str, hint: str = "auto") -> str:
    h = str(hint or "auto").strip().lower()
    if h in ("douyin", "bilibili"):
        return h
    s = str(url or "").strip()
    if _BILI_HINT.search(s):
        return "bilibili"
    if _DOUYIN_HINT.search(s):
        return "douyin"
    return "douyin"


def _normalize_reason(reason: str) -> str:
    r = str(reason or "DL_FAIL").strip().upper()
    if r in ("NEED_COOKIE", "NO_VIDEO", "DL_TIMEOUT", "DL_NET", "DL_FAIL", "FOLDER_NOT_FOUND"):
        return r
    if r in ("TIMEOUT",):
        return "DL_TIMEOUT"
    if r in ("NET", "RESOLVE_NET"):
        return "DL_NET"
    return "DL_FAIL"


def _fetch_douyin(args: argparse.Namespace) -> dict:
    cookies = douyin_core.load_cookies(args.cookies)
    aweme_id = douyin_core.resolve_aweme_id(args.url, cookies)
    if not aweme_id:
        raise douyin_core.DouyinError("DL_FAIL", f"从链接里认不出 aweme_id：{args.url[:120]}")

    detail = douyin_core.fetch_detail(aweme_id, cookies)
    video = detail.get("video") or {}
    play_urls = douyin_core.select_video_urls(video, gear=args.gear)
    if not play_urls:
        raise douyin_core.DouyinError("NO_VIDEO", "这条没有可下载的播放地址（可能是图文，不是视频）")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_file = douyin_core.download(play_urls, out_path, cookies)

    author = douyin_core.flat((detail.get("author") or {}).get("nickname"))
    desc = douyin_core.flat(detail.get("desc"))
    topics = douyin_core._topics(detail)
    source_meta = {
        "platform": "douyin",
        "id": aweme_id,
        "aweme_id": aweme_id,
        "url": f"https://www.douyin.com/video/{aweme_id}",
        "title": desc,
        "author": author,
        "author_sec_uid": str((detail.get("author") or {}).get("sec_uid") or ""),
        "desc": desc,
        "topics": topics,
        "gear": args.gear,
    }

    if args.ai_prep:
        prep = media_prep.prepare_ai_media(
            raw_file,
            out_video=out_path,
            extract_audio=args.extract_audio,
            max_mb=args.max_mb,
            extra_meta=source_meta,
        )
    else:
        prep = {
            "file": str(Path(raw_file).resolve()),
            "audio_file": "",
            "clips_dir": "",
            "clips": [],
            "meta_file": "",
            "probe": media_prep.probe_media(raw_file),
            "transcoded": False,
            "ai_ready": False,
        }

    return {
        "ok": True,
        "platform": "douyin",
        "id": aweme_id,
        "aweme_id": aweme_id,
        "title": desc,
        "author": author,
        "desc": desc,
        "topics": topics,
        **prep,
    }


def _fetch_bilibili(args: argparse.Namespace) -> dict:
    auth = bilibili_core.load_auth(args.cookies)
    url = args.url.strip()
    meta = bilibili_core.fetch_meta(url, auth)
    out_path = Path(args.out)
    raw_file = bilibili_core.download(url, out_path, auth, mode=args.mode, gear=args.gear)

    bvid = meta.get("bvid", "")
    title = meta.get("title", "")
    author = meta.get("author", "")
    desc = meta.get("desc", "")
    source_meta = {
        "platform": "bilibili",
        "id": bvid,
        "bvid": bvid,
        "url": url,
        "title": title,
        "author": author,
        "desc": desc,
        "mode": args.mode,
        "gear": args.gear,
    }

    if args.ai_prep and args.mode != "audio":
        target_video = out_path if Path(raw_file).suffix.lower() == ".mp4" else Path(raw_file).with_suffix(".mp4")
        prep = media_prep.prepare_ai_media(
            raw_file,
            out_video=target_video,
            extract_audio=args.extract_audio,
            max_mb=args.max_mb,
            extra_meta=source_meta,
        )
    else:
        prep = {
            "file": str(Path(raw_file).resolve()),
            "audio_file": str(Path(raw_file).resolve()) if args.mode == "audio" else "",
            "clips_dir": "",
            "clips": [],
            "meta_file": "",
            "probe": media_prep.probe_media(raw_file),
            "transcoded": False,
            "ai_ready": False,
        }

    return {
        "ok": True,
        "platform": "bilibili",
        "id": bvid,
        "bvid": bvid,
        "title": title,
        "author": author,
        "desc": desc,
        "audio_only": args.mode == "audio",
        **prep,
    }


def _cmd_fetch(args: argparse.Namespace) -> int:
    platform = detect_platform(args.url, args.platform)
    try:
        if platform == "bilibili":
            payload = _fetch_bilibili(args)
        else:
            payload = _fetch_douyin(args)
    except (douyin_core.DouyinError, bilibili_core.FetchError) as exc:
        reason = _normalize_reason(exc.reason)
        print(f"[{platform}] {reason}: {exc.detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": reason, "detail": exc.detail}, ensure_ascii=False))
        return 1
    except media_prep.PrepError as exc:
        print(f"[{platform}] DL_FAIL: {exc}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": "DL_FAIL", "detail": str(exc)}, ensure_ascii=False))
        return 1
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        print(f"[{platform}] DL_FAIL: {detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": "DL_FAIL", "detail": detail}, ensure_ascii=False))
        return 1

    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _cmd_prepare(args: argparse.Namespace) -> int:
    try:
        extra = json.loads(args.meta_json) if args.meta_json else {}
        prep = media_prep.prepare_ai_media(
            args.input,
            out_video=args.out or args.input,
            extract_audio=args.extract_audio,
            audio_path=args.audio_out or None,
            clips_dir=args.clips_dir or None,
            meta_path=args.meta_out or None,
            extra_meta=extra,
            max_mb=args.max_mb,
            transcode=not args.no_transcode,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "reason": "PREP_FAIL", "detail": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    print(json.dumps(prep, ensure_ascii=False))
    return 0


def _cmd_favorites(args: argparse.Namespace) -> int:
    platform = str(args.platform or "douyin").strip().lower()
    if platform != "douyin":
        print(json.dumps({"ok": False, "reason": "DL_FAIL", "detail": f"暂不支持收藏夹平台：{platform}"}, ensure_ascii=False))
        return 1
    try:
        cookies = douyin_core.load_cookies(args.cookies)
        if not douyin_core.has_uifid(cookies):
            raise douyin_core.DouyinError("NEED_COOKIE", "cookie 里没有 uifid——缺登录态或已过期")

        if args.list_folders:
            folders = douyin_core.list_collect_folders(cookies, page_limit=max(1, int(args.page_limit)), count=args.count)
            print(json.dumps({"ok": True, "platform": "douyin", "folders": folders}, ensure_ascii=False))
            return 0

        folder_id = str(args.folder_id or "").strip()
        folder_info: dict
        if folder_id:
            folder_info = {
                "collects_id": folder_id,
                "name": str(args.folder or "").strip(),
                "total_number": 0,
            }
        else:
            folder_info = douyin_core.resolve_collect_folder(args.folder, cookies)
            folder_id = folder_info["collects_id"]

        items = douyin_core.list_collect_videos(
            folder_id,
            cookies,
            page_limit=max(1, int(args.page_limit)),
            count=max(1, int(args.count)),
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "platform": "douyin",
                    "folder": {
                        "collects_id": folder_info["collects_id"],
                        "name": folder_info.get("name", ""),
                        "total_number": int(folder_info.get("total_number") or 0),
                    },
                    "items": items,
                },
                ensure_ascii=False,
            )
        )
        return 0
    except douyin_core.DouyinError as exc:
        reason = _normalize_reason(exc.reason)
        print(f"[douyin:favorites] {reason}: {exc.detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": reason, "detail": exc.detail}, ensure_ascii=False))
        return 1
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        print(f"[douyin:favorites] DL_FAIL: {detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": "DL_FAIL", "detail": detail}, ensure_ascii=False))
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="统一 AI 视频参考资料取流与预处理 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch", help="下载并标准化抖音/B站视频")
    p_fetch.add_argument("--url", required=True, help="抖音/B站链接或视频 ID")
    p_fetch.add_argument("--out", required=True, help="输出主视频路径")
    p_fetch.add_argument("--platform", default="auto", choices=("auto", "douyin", "bilibili"))
    p_fetch.add_argument("--cookies", default=None, help="Netscape cookie 文件")
    p_fetch.add_argument("--gear", default="ai", choices=("ai", "720p", "1080p", "highest", "lowest"))
    p_fetch.add_argument("--mode", default="video", choices=("video", "audio"), help="B站模式：video(默认) 或 audio")
    p_fetch.add_argument("--ai-prep", action=argparse.BooleanOptionalAction, default=True, help="启用 AI 标准化后处理")
    p_fetch.add_argument("--extract-audio", action=argparse.BooleanOptionalAction, default=True, help="另抽高保真原声 .m4a")
    p_fetch.add_argument("--max-mb", type=float, default=media_prep.DEFAULT_MAX_MB, help="超过此 MB 自动分片")
    p_fetch.set_defaults(func=_cmd_fetch)

    p_prep = sub.add_parser("prepare", help="对本地视频执行 AI 标准化后处理")
    p_prep.add_argument("--input", required=True, help="输入视频路径")
    p_prep.add_argument("--out", default="", help="输出视频路径（默认原地更新）")
    p_prep.add_argument("--audio-out", default="", help="高保真音频输出路径")
    p_prep.add_argument("--clips-dir", default="", help="分片目录路径")
    p_prep.add_argument("--meta-out", default="", help="元数据 JSON 输出路径")
    p_prep.add_argument("--meta-json", default="", help="附加来源元数据 JSON 字符串")
    p_prep.add_argument("--extract-audio", action=argparse.BooleanOptionalAction, default=True)
    p_prep.add_argument("--no-transcode", action="store_true")
    p_prep.add_argument("--max-mb", type=float, default=media_prep.DEFAULT_MAX_MB)
    p_prep.set_defaults(func=_cmd_prepare)

    p_fav = sub.add_parser("favorites", help="枚举或拉取自定义收藏夹作品列表")
    p_fav.add_argument("--platform", default="douyin", choices=("douyin",))
    p_fav.add_argument("--cookies", default=None, help="Netscape cookie 文件")
    p_fav.add_argument("--folder", default="", help="收藏夹名称")
    p_fav.add_argument("--folder-id", default="", help="已知收藏夹 ID（传入后跳过按名查找）")
    p_fav.add_argument("--list-folders", action="store_true", help="仅列出全部自定义收藏夹")
    p_fav.add_argument("--page-limit", type=int, default=5, help="最大翻页数")
    p_fav.add_argument("--count", type=int, default=20, help="每页数量")
    p_fav.set_defaults(func=_cmd_favorites)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
