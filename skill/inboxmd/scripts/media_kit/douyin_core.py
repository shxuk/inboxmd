#!/usr/bin/env python3
"""抖音统一接口与可靠下载核心（双项目同源共用）。

能力：
- 双签名（a_bogus + verifyFp/fp + x-secsdk-web-signature）请求 detail / post / profile
- 面向 AI 参考资料的智能选流（默认 gear="ai"：仅选音画合一 mp4，720p H.264 优先）
- 断点续传（Range: bytes=offset-）+ 指数退避重试 + 多 CDN url_list 轮换 + .part 原子落盘
- Netscape Cookie 读取与登录态过期检测
"""
from __future__ import annotations

import datetime as _dt
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from .abogus import ABogus  # noqa: E402
    from . import websign  # noqa: E402
except ImportError:
    from abogus import ABogus  # noqa: E402
    import websign  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
POST_API = "https://www.douyin.com/aweme/v1/web/aweme/post/?"
DETAIL_API = "https://www.douyin.com/aweme/v1/web/aweme/detail/?"
PROFILE_API = "https://www.douyin.com/aweme/v1/web/user/profile/other/?"
IES_USER_API = "https://www.iesdouyin.com/web/api/v2/user/info/?"
COLLECTS_LIST_API = "https://www.douyin.com/aweme/v1/web/collects/list/?"
COLLECTS_VIDEO_API = "https://www.douyin.com/aweme/v1/web/collects/video/list/?"
COLLECTS_REFERER = "https://www.douyin.com/user/self?showTab=favorite_collection"

HTTP_TIMEOUT = 25
DOWNLOAD_TIMEOUT = 180
RETRY_ATTEMPTS = 3
RETRY_BASE_DELAY = 1.5
CHUNK_BYTES = 1 << 20

AUTH_COOKIE_NAMES = ("sessionid", "sessionid_ss", "sid_tt")

_ID_PATTERNS = (
    re.compile(r"/video/(\d{5,})"),
    re.compile(r"/note/(\d{5,})"),
    re.compile(r"[?&]modal_id=(\d{5,})"),
    re.compile(r"/share/video/(\d{5,})"),
)
_BARE_ID = re.compile(r"^\d{5,}$")
_SEC_UID_RE = re.compile(r"/user/(MS4wLjAB[\w-]+)")
_VIDEO_ID_RE = re.compile(r"/video/(\d{5,})|modal_id=(\d{5,})")
_USER_PATH_RE = re.compile(r"/user/([\w.-]{2,80})")
_UNIQUE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{2,60}$")

_HEVC_MARKERS = ("h265", "hevc", "bytevc1", "bytevc2", "hvc1", "hev1")


class DouyinError(Exception):
    """带统一 reason 键的异常（兼容 kbinbox receiptFor 分支与 layman 日志）。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def flat(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


_flat = flat


def with_retry(fn, attempts: int = RETRY_ATTEMPTS, base_delay: float = RETRY_BASE_DELAY):
    """对瞬态网络/SSL/连接中断做指数退避重试。

    - HTTP 4xx（除 429）为服务端明确拒绝，立即抛出不重试；
    - HTTP 429 / 5xx 最多重试 1 次；
    - SSL / ConnectionReset / IncompleteRead / URLError / TimeoutError 退避重试。
    """
    max_tries = max(1, int(attempts))
    for attempt in range(max_tries):
        try:
            return fn()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt == 0 and max_tries > 1:
                time.sleep(base_delay)
                continue
            raise
        except Exception:
            if attempt + 1 >= max_tries:
                raise
            time.sleep(base_delay * (2 ** attempt))


def load_cookies(path: str | None) -> dict[str, str]:
    """Netscape cookie 文件 -> {名字: 值}。文件缺失或读不动返回空表。"""
    jar: dict[str, str] = {}
    if not path:
        return jar
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return jar
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            jar[parts[5]] = parts[6]
    return jar


def cookie_header(cookies: dict[str, str] | None) -> str:
    if not cookies:
        return ""
    return "; ".join(f"{n}={v}" for n, v in cookies.items())


def has_uifid(cookies: dict[str, str] | None) -> bool:
    """判断 cookie 表里是否包含可用 uifid（双签名必需），屏蔽外层对 websign 的直接依赖。"""
    if not cookies:
        return False
    return bool(websign.pick_uifid(cookies))


def check_cookies_auth(path: str | None, now_ts: float | None = None) -> dict:
    """校验 Netscape cookie 文件中的登录态凭据是否存在且未过期。

    返回 {"ok": bool, "reason": "ok"|"missing_file"|"missing_auth"|"expired", "expiresAt": str|None}。
    """
    if not path:
        return {"ok": False, "reason": "missing_file", "expiresAt": None}
    p = Path(path)
    if not p.exists():
        return {"ok": False, "reason": "missing_file", "expiresAt": None}
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {"ok": False, "reason": "missing_file", "expiresAt": None}

    now = time.time() if now_ts is None else float(now_ts)
    tz = _dt.timezone(_dt.timedelta(hours=8))
    found: list[int] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and parts[5] in AUTH_COOKIE_NAMES and parts[6]:
            try:
                exp = int(float(parts[4] or 0))
            except ValueError:
                exp = 0
            found.append(exp)

    if not found:
        return {"ok": False, "reason": "missing_auth", "expiresAt": None}

    valid_exps = [e for e in found if e == 0 or e > now]
    if valid_exps:
        timed = [e for e in valid_exps if e > 0]
        expires_at = _dt.datetime.fromtimestamp(min(timed), tz).isoformat() if timed else None
        return {"ok": True, "reason": "ok", "expiresAt": expires_at}

    latest_exp = max(found)
    return {
        "ok": False,
        "reason": "expired",
        "expiresAt": _dt.datetime.fromtimestamp(latest_exp, tz).isoformat(),
    }


def _base_params() -> dict[str, str]:
    """detail / post 接口共用的固定参数表。"""
    return {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
        "pc_client_type": "1",
        "version_code": "170400",
        "version_name": "17.4.0",
        "cookie_enabled": "true",
        "screen_width": "1920",
        "screen_height": "1080",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Chrome",
        "browser_version": "130.0.0.0",
        "browser_online": "true",
        "engine_name": "Blink",
        "engine_version": "130.0.0.0",
        "os_name": "Windows",
        "os_version": "10",
        "cpu_core_num": "8",
        "device_memory": "8",
        "platform": "PC",
        "downlink": "10",
        "effective_type": "4g",
        "round_trip_time": "50",
    }


def _to_pairs(query: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for part in query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        pairs.append((urllib.parse.unquote(name), urllib.parse.unquote(value)))
    return pairs


def _signed_request(
    api: str, params: dict[str, str], cookies: dict[str, str], referer: str = "https://www.douyin.com/"
) -> str:
    """对参数表算双签名并发请求（带瞬态重试），返回响应体字符串。"""
    uifid = websign.pick_uifid(cookies)
    if not uifid:
        raise DouyinError("NEED_COOKIE", "cookie 里没有 uifid——缺登录态或已过期")

    query = urllib.parse.urlencode(params)
    bogus = ABogus(UA).get_value(query)
    with_bogus = query + "&a_bogus=" + urllib.parse.quote(bogus, safe="")

    pairs = _to_pairs(with_bogus)
    verify_fp = cookies.get(websign.VERIFY_FP_COOKIE)
    if verify_fp:
        for name in websign.VERIFY_FP_PARAMS:
            pairs.append((name, verify_fp))
    signed_query, _sig, ws_headers = websign.sign(pairs, uifid)

    headers = {
        "User-Agent": UA,
        "Referer": referer or "https://www.douyin.com/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Cookie": cookie_header(cookies),
    }
    headers.update(ws_headers)

    def _once() -> str:
        req = urllib.request.Request(api + signed_query, headers=headers)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return resp.read().decode("utf-8", "ignore")

    try:
        return with_retry(_once, attempts=2, base_delay=RETRY_BASE_DELAY)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        if "Blocked" in body or "Argus" in body or "Signature" in body:
            raise DouyinError("SIGN_BLOCKED", f"被 Argus 拦截（HTTP {exc.code}）：{body[:200]}") from exc
        raise DouyinError("HTTP", f"接口 HTTP {exc.code}：{body[:200]}") from exc
    except Exception as exc:
        reason = "DL_TIMEOUT" if "timed out" in str(exc).lower() else "DL_NET"
        raise DouyinError(reason, f"请求失败：{type(exc).__name__}: {exc}") from exc


def video_gear() -> str:
    """档位策略：ai（默认，720p H.264 优先）/ 720p / 1080p / highest / lowest。"""
    return os.environ.get("DOUYIN_VIDEO_GEAR", "ai").strip().lower() or "ai"


def _is_hevc_gear(gear_obj: dict) -> bool:
    if int(gear_obj.get("is_h265") or 0) == 1 or int(gear_obj.get("is_bytevc1") or 0) == 1:
        return True
    marker = " ".join(
        str(gear_obj.get(k) or "").lower() for k in ("gear_name", "codec_type", "video_codec", "quality_type")
    )
    if any(m in marker for m in _HEVC_MARKERS):
        return True
    play_addr = gear_obj.get("play_addr") or {}
    addr_marker = str(play_addr.get("uri") or "").lower()
    if any(m in addr_marker for m in ("bytevc1", "bytevc2", "hevc", "h265")):
        return True
    return False


def _short_side(gear_obj: dict, fallback_video: dict) -> int:
    pa = gear_obj.get("play_addr") or {}
    w = int(pa.get("width") or fallback_video.get("width") or 0)
    h = int(pa.get("height") or fallback_video.get("height") or 0)
    if w > 0 and h > 0:
        return min(w, h)
    name = str(gear_obj.get("gear_name") or "")
    for num in (2160, 1440, 1080, 720, 540, 480, 360):
        if str(num) in name:
            return num
    return 0


def _bucket_rank(short: int, target: str) -> int:
    """数值越小优先级越高。"""
    if target in ("ai", "720p"):
        if 680 <= short <= 800:
            return 0  # 720p 最优：AI 视觉清晰且体积适中
        if 801 <= short <= 1150:
            return 1  # 1080p 次优
        if 480 <= short <= 679:
            return 2  # 540p 可用
        if short > 1150:
            return 3  # 2K/4K 过大，后续可缩
        return 4
    if target == "1080p":
        if 801 <= short <= 1150:
            return 0
        if 680 <= short <= 800:
            return 1
        if 480 <= short <= 679:
            return 2
        return 3
    return 0


def _dedupe_urls(urls: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        s = str(u or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def select_video_urls(video: dict, gear: str | None = None) -> list[str]:
    """根据策略返回按优先级排序的 CDN 播放地址列表（首选音画合一 mp4 流）。

    策略：
    - ai / 720p（默认）：720p > 1080p > 540p；同分辨率内优先 H.264、码率高且清晰的一条
    - 1080p：1080p > 720p > 540p；同分辨率优先 H.264
    - highest：最高码率档（同分辨率优先 H.264）
    - lowest：最低码率档（省流量模式）
    """
    policy = (gear or video_gear()).strip().lower() or "ai"
    if policy not in ("ai", "720p", "1080p", "highest", "lowest"):
        policy = "ai"

    gears = [
        g
        for g in (video.get("bit_rate") or [])
        if isinstance(g, dict) and (g.get("play_addr") or {}).get("url_list") and int(g.get("bit_rate") or 0) > 0
    ]
    # 严守 format == "mp4"：dash 流只有视频轨无音轨
    muxed = [g for g in gears if str(g.get("format") or "").strip().lower() == "mp4"]
    pool = muxed or gears

    fallback_urls = list(((video.get("play_addr") or {}).get("url_list")) or [])
    if not pool:
        return _dedupe_urls(fallback_urls)

    def _sort_key(g: dict) -> tuple:
        short = _short_side(g, video)
        hevc = 1 if _is_hevc_gear(g) else 0
        br = int(g.get("bit_rate") or 0)
        if policy == "lowest":
            return (0, 0, br, hevc)
        if policy == "highest":
            return (0, -short, hevc, -br)
        # ai / 720p / 1080p
        return (_bucket_rank(short, policy), hevc, -br, -short)

    ranked = sorted(pool, key=_sort_key)
    ordered_urls: list[str] = []
    # 先放最优档位的全部 CDN 镜像，再把次优档位（仅限 mp4）与兜底 play_addr 排在后面
    for g in ranked[:2]:
        ordered_urls.extend((g.get("play_addr") or {}).get("url_list") or [])
    ordered_urls.extend(fallback_urls)
    return _dedupe_urls(ordered_urls)


def _pick_play_url(video: dict, gear: str | None = None) -> str:
    urls = select_video_urls(video, gear=gear)
    return urls[0] if urls else ""


def _topics(it: dict) -> str:
    names: list[str] = []
    for entry in it.get("text_extra") or []:
        name = flat((entry or {}).get("hashtag_name"))
        if name and name not in names:
            names.append(name)
    for entry in it.get("cha_list") or []:
        name = flat((entry or {}).get("cha_name"))
        if name and name not in names:
            names.append(name)
    return ",".join(names)


def _slim(it: dict) -> dict:
    """原始 aweme → 精简条目（含图文/视频区分字段与多 CDN 列表）。"""
    video = it.get("video") or {}
    play_urls = select_video_urls(video)
    play_url = play_urls[0] if play_urls else ""
    cover = ""
    cover_list = ((video.get("cover") or {}).get("url_list")) or []
    if cover_list:
        cover = cover_list[0]
    author = it.get("author") or {}
    avatar = ""
    avatar_list = ((author.get("avatar_thumb") or {}).get("url_list")) or []
    if avatar_list:
        avatar = avatar_list[0]
    return {
        "aweme_id": str(it.get("aweme_id") or ""),
        "desc": flat(it.get("desc")),
        "create_time": it.get("create_time") or 0,
        "duration": int(video.get("duration") or 0) // 1000,
        "topics": _topics(it),
        "play_url": play_url,
        "play_urls": play_urls,
        "is_video": bool(play_url),
        "cover": cover,
        "author": flat(author.get("nickname")),
        "author_sec_uid": str(author.get("sec_uid") or ""),
        "avatar": avatar,
        "url": f"https://www.douyin.com/video/{it.get('aweme_id')}",
    }


def _parse_signed_json(body: str, label: str) -> dict:
    """解析双签名接口 JSON 响应，拦截未登录降级与非 0 状态码。"""
    try:
        data = json.loads(body)
    except Exception as exc:
        raise DouyinError("BAD_JSON", f"{label} 响应不是 JSON：{exc}") from exc

    if not isinstance(data, dict):
        raise DouyinError("BAD_JSON", f"{label} 响应不是 JSON 对象")

    status_code = data.get("status_code")
    if status_code not in (0, None):
        status_msg = flat(data.get("status_msg"))
        if status_code == 8 or "未登录" in status_msg or "登录" in status_msg:
            raise DouyinError("NEED_COOKIE", f"抖音登录态已失效（status_code={status_code} {status_msg}）")
        raise DouyinError("API_ERR", f"{label} 返回异常（status_code={status_code} {status_msg}）")

    not_login = data.get("not_login_module")
    if isinstance(not_login, dict) and not_login.get("guide_login_tip_exist") is True:
        raise DouyinError(
            "NEED_COOKIE",
            "抖音登录态已失效，接口已降级为未登录游客视图，请重新扫码登录并导出 Cookie",
        )
    return data


def _parse_post_page(body: str, max_cursor: str = "0") -> tuple[list[dict], bool, str]:
    """解析 aweme/post 响应体，显式拦截未登录游客降级与非 0 状态码。"""
    data = _parse_signed_json(body, "post 接口")
    items = [_slim(it) for it in (data.get("aweme_list") or [])]
    has_more = bool(data.get("has_more"))
    next_cursor = data.get("max_cursor")
    return items, has_more, str(next_cursor if next_cursor is not None else max_cursor)


def list_collect_folders(cookies: dict[str, str], page_limit: int = 10, count: int = 20) -> list[dict]:
    """枚举当前登录账号的自定义收藏夹列表（实测该接口仅支持 GET）。"""
    out: list[dict] = []
    seen: set[str] = set()
    cursor = "0"
    for _ in range(max(1, int(page_limit))):
        params = _base_params()
        params.update({
            "cursor": str(cursor),
            "count": str(max(1, int(count))),
        })
        body = _signed_request(COLLECTS_LIST_API, params, cookies, referer=COLLECTS_REFERER)
        data = _parse_signed_json(body, "collects/list 接口")
        raw_list = data.get("collects_list") or []
        if not raw_list:
            break
        added = 0
        for c in raw_list:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("collects_id_str") or c.get("collects_id") or "").strip()
            if not cid or cid in seen:
                continue
            seen.add(cid)
            added += 1
            out.append({
                "collects_id": cid,
                "name": flat(c.get("collects_name")),
                "total_number": int(c.get("total_number") or 0),
                "system_type": int(c.get("system_type") or 0),
                "status": int(c.get("status") or 0),
            })
        has_more = bool(data.get("has_more"))
        next_cursor = str(data.get("cursor") if data.get("cursor") is not None else cursor)
        if not has_more or added == 0 or next_cursor == cursor:
            break
        cursor = next_cursor
    return out


def resolve_collect_folder(folder_name: str, cookies: dict[str, str], page_limit: int = 10) -> dict:
    """按收藏夹名称精确查找（忽略首尾空白），找不到抛 FOLDER_NOT_FOUND。"""
    target = str(folder_name or "").strip()
    if not target:
        raise DouyinError("FOLDER_NOT_FOUND", "未指定抖音收藏夹名称")
    folders = list_collect_folders(cookies, page_limit=page_limit)
    for folder in folders:
        if folder["name"].strip() == target:
            return folder
    raise DouyinError("FOLDER_NOT_FOUND", f"未找到抖音收藏夹：{target}")


def list_collect_videos(
    collects_id: str, cookies: dict[str, str], page_limit: int = 5, count: int = 20
) -> list[dict]:
    """拉取指定自定义收藏夹内的作品列表（保持接口返回顺序，实测该接口仅支持 GET）。"""
    cid = str(collects_id or "").strip()
    if not cid:
        raise DouyinError("FOLDER_NOT_FOUND", "收藏夹 ID 为空")
    out: list[dict] = []
    seen: set[str] = set()
    cursor = "0"
    for _ in range(max(1, int(page_limit))):
        params = _base_params()
        params.update({
            "collects_id": cid,
            "cursor": str(cursor),
            "count": str(max(1, int(count))),
        })
        body = _signed_request(COLLECTS_VIDEO_API, params, cookies, referer=COLLECTS_REFERER)
        data = _parse_signed_json(body, "collects/video/list 接口")
        raw_list = data.get("aweme_list") or []
        if not raw_list:
            break
        added = 0
        for it in raw_list:
            if not isinstance(it, dict):
                continue
            item = _slim(it)
            item["aweme_type"] = int(it.get("aweme_type") or 0)
            aid = item["aweme_id"]
            if not aid or aid in seen:
                continue
            seen.add(aid)
            added += 1
            out.append(item)
        has_more = bool(data.get("has_more"))
        next_cursor = str(data.get("cursor") if data.get("cursor") is not None else cursor)
        if not has_more or added == 0 or next_cursor == cursor:
            break
        cursor = next_cursor
    return out


def fetch_detail(aweme_id: str, cookies: dict[str, str]) -> dict:
    """拉取单条作品详情，返回 aweme_detail。"""
    params = _base_params()
    params["aweme_id"] = str(aweme_id).strip()
    body = _signed_request(DETAIL_API, params, cookies)
    try:
        data = json.loads(body)
    except Exception as exc:
        raise DouyinError("BAD_JSON", f"detail 返回不是 JSON：{exc}") from exc

    status_code = data.get("status_code")
    if status_code not in (0, None):
        status_msg = flat(data.get("status_msg"))
        if status_code == 8 or "未登录" in status_msg:
            raise DouyinError("NEED_COOKIE", f"抖音登录态已失效（status_code={status_code} {status_msg}）")

    detail = data.get("aweme_detail")
    if not detail:
        why = (data.get("filter_detail") or {}).get("filter_reason") or ""
        raise DouyinError("NO_VIDEO", f"拿不到 aweme_detail（视频可能已删除或不可见）{why}")
    return detail


def list_posts_page(
    sec_user_id: str, cookies: dict[str, str], max_cursor: str = "0", count: int = 18
) -> tuple[list[dict], bool, str]:
    params = _base_params()
    params.update({
        "sec_user_id": sec_user_id,
        "count": str(count),
        "max_cursor": str(max_cursor),
        "locate_query": "false",
        "publish_video_strategy_type": "2",
    })
    body = _signed_request(POST_API, params, cookies)
    return _parse_post_page(body, max_cursor)


def list_posts(sec_user_id: str, cookies: dict[str, str], count: int = 18) -> list[dict]:
    items, _has_more, _cursor = list_posts_page(sec_user_id, cookies, "0", count)
    return items


def list_posts_paged(
    sec_user_id: str, cookies: dict[str, str], page_limit: int = 5, count: int = 18, until_ts: float = 0.0
) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    cursor = "0"
    for page in range(max(1, page_limit)):
        items, has_more, next_cursor = list_posts_page(sec_user_id, cookies, cursor, count)
        if not items:
            break
        for it in items:
            if it["aweme_id"] and it["aweme_id"] not in seen:
                seen.add(it["aweme_id"])
                out.append(it)
        oldest = min((it.get("create_time") or 0) for it in items)
        if page > 0 and until_ts > 0 and oldest and oldest < until_ts:
            break
        if not has_more:
            break
        cursor = next_cursor or cursor
    out.sort(key=lambda x: x.get("create_time") or 0, reverse=True)
    return out


def _parse_content_range_total(header_val: str | None) -> int | None:
    if not header_val:
        return None
    m = re.search(r"/(\d+)\s*$", str(header_val))
    return int(m.group(1)) if m else None


def _download_single_url(
    play_url: str,
    part_path: Path,
    headers_base: dict[str, str],
    *,
    attempts: int,
    timeout: int,
    allow_resume: bool,
) -> int:
    """下载单个 URL 到 part_path（支持 Range 断点续传与 Content-Length 校验）。"""
    max_tries = max(1, int(attempts))
    last_exc: Exception | None = None

    if not allow_resume and part_path.exists():
        part_path.unlink(missing_ok=True)

    for attempt in range(max_tries):
        offset = part_path.stat().st_size if part_path.exists() else 0
        headers = dict(headers_base)
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"

        try:
            req = urllib.request.Request(play_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status == 416:
                    # 已有完整文件
                    return offset

                content_length_raw = resp.headers.get("Content-Length")
                content_length = int(content_length_raw) if content_length_raw and content_length_raw.isdigit() else None
                range_total = _parse_content_range_total(resp.headers.get("Content-Range"))

                if status == 206 and offset > 0:
                    mode = "ab"
                    expected_total = range_total if range_total is not None else (
                        offset + content_length if content_length is not None else None
                    )
                else:
                    mode = "wb"
                    offset = 0
                    expected_total = content_length

                written = 0
                with open(part_path, mode) as f:
                    while True:
                        chunk = resp.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        f.write(chunk)
                        written += len(chunk)

                final_size = offset + written
                if content_length is not None and written < content_length:
                    raise http.client.IncompleteRead(b"", content_length - written)
                if expected_total is not None and final_size < expected_total:
                    raise http.client.IncompleteRead(b"", expected_total - final_size)
                if final_size <= 0:
                    raise DouyinError("DL_FAIL", "下载完成但文件为空")
                return final_size

        except urllib.error.HTTPError as exc:
            if exc.code == 416 and offset > 0:
                return offset
            last_exc = exc
            # 4xx（除 429）服务端明确拒绝，不再重试当前 URL，交给上层切换 CDN
            if exc.code not in (429, 500, 502, 503, 504):
                raise
            if attempt + 1 >= max_tries:
                raise
            time.sleep(RETRY_BASE_DELAY * (2 ** attempt))
        except DouyinError:
            raise
        except Exception as exc:
            last_exc = exc
            if attempt + 1 >= max_tries:
                raise
            time.sleep(RETRY_BASE_DELAY * (2 ** attempt))

    if last_exc:
        raise last_exc
    raise DouyinError("DL_FAIL", "下载失败")


def download(
    play_urls: str | list[str],
    out_path: str | Path,
    cookies: dict[str, str] | None = None,
    *,
    attempts: int = RETRY_ATTEMPTS,
    timeout: int = DOWNLOAD_TIMEOUT,
) -> str:
    """下载视频到 out_path（支持多 CDN 轮换、指数退避重试、Range 断点续传与 .part 原子落盘）。"""
    urls = _dedupe_urls([play_urls] if isinstance(play_urls, str) else list(play_urls))
    if not urls:
        raise DouyinError("NO_VIDEO", "没有可下载的播放地址")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    part_path = out.with_name(out.name + ".part")
    # 启动一次新下载前先清理可能残留的历史 .part，避免跨 URL 续传串文件
    part_path.unlink(missing_ok=True)

    headers_base = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Cookie": cookie_header(cookies),
    }

    last_exc: Exception | None = None
    for idx, url in enumerate(urls):
        try:
            _download_single_url(
                url,
                part_path,
                headers_base,
                attempts=attempts,
                timeout=timeout,
                allow_resume=False,
            )
            if not part_path.exists() or part_path.stat().st_size <= 0:
                raise DouyinError("DL_FAIL", "下载完成但文件为空")
            os.replace(part_path, out)
            return str(out)
        except Exception as exc:
            last_exc = exc
            part_path.unlink(missing_ok=True)

    if isinstance(last_exc, DouyinError):
        raise last_exc
    if isinstance(last_exc, urllib.error.HTTPError):
        raise DouyinError("DL_FAIL", f"下载播放地址 HTTP {last_exc.code}") from last_exc
    reason = "DL_TIMEOUT" if "timed out" in str(last_exc or "").lower() else "DL_NET"
    raise DouyinError(reason, f"下载播放地址失败：{type(last_exc).__name__}: {last_exc}") from last_exc


def resolve_short_url(url: str, cookies: dict[str, str] | None = None) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Cookie": cookie_header(cookies)})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return resp.geturl()
    except Exception:
        return None


def resolve_aweme_id(url: str, cookies: dict[str, str] | None = None) -> str | None:
    """从链接或短链里提取 aweme_id；裸 ID 原样返回。"""
    target = str(url or "").strip()
    if _BARE_ID.match(target):
        return target
    for pattern in _ID_PATTERNS:
        found = pattern.search(target)
        if found:
            return found.group(1)
    final = resolve_short_url(target, cookies)
    if not final:
        return None
    for pattern in _ID_PATTERNS:
        found = pattern.search(final)
        if found:
            return found.group(1)
    return None


def extract_sec_user_id(source: str, cookies: dict[str, str]) -> str | None:
    s = str(source or "").strip()
    if s.startswith("MS4wLjAB"):
        return s
    m = _SEC_UID_RE.search(s)
    if m:
        return m.group(1)
    if "v.douyin.com" in s:
        final = resolve_short_url(s, cookies)
        if final:
            m = _SEC_UID_RE.search(final)
            if m:
                return m.group(1)
    return None


def _http_json(url: str, cookies: dict[str, str]) -> dict:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Referer": "https://www.douyin.com/", "Cookie": cookie_header(cookies)}
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as exc:
        raise DouyinError("RESOLVE_HTTP", f"解析请求 HTTP {exc.code}") from exc
    except Exception as exc:
        raise DouyinError("RESOLVE_NET", f"解析请求失败：{type(exc).__name__}: {exc}") from exc


def _profile_fields(user: dict) -> dict:
    return {
        "secUserId": flat(user.get("sec_uid")),
        "name": flat(user.get("nickname")),
        "uniqueId": flat(user.get("unique_id")) or flat(user.get("short_id")),
    }


def fetch_profile(sec_user_id: str, cookies: dict[str, str]) -> dict:
    params = _base_params()
    params.update({
        "sec_user_id": sec_user_id,
        "publish_video_strategy_type": "2",
        "personal_center_strategy": "1",
    })
    data = json.loads(_signed_request(PROFILE_API, params, cookies))
    user = data.get("user") or {}
    if not user:
        raise DouyinError("USER_NOT_FOUND", f"未找到该博主：{sec_user_id}")
    return _profile_fields(user)


def fetch_by_unique_id(unique_id: str, cookies: dict[str, str]) -> dict:
    data = _http_json(IES_USER_API + urllib.parse.urlencode({"unique_id": unique_id}), cookies)
    user = data.get("user_info") or {}
    if not user or data.get("status_code") not in (0, None):
        raise DouyinError("USER_NOT_FOUND", f"未找到抖音号：{unique_id}")
    return _profile_fields(user)


def resolve_user(source: str, cookies: dict[str, str]) -> dict:
    s = str(source or "").strip()
    if not s:
        raise DouyinError("BAD_INPUT", "输入为空")

    if "://" in s:
        target = s
        if "v.douyin.com" in s:
            target = resolve_short_url(s, cookies) or s
        m = _USER_PATH_RE.search(target)
        if not m:
            raise DouyinError("BAD_INPUT", "链接里没有博主主页，请用主页链接或分享链接")
        ident = m.group(1)
        profile = fetch_profile(ident, cookies) if ident.startswith("MS4wLjAB") else fetch_by_unique_id(ident, cookies)
        if not profile.get("secUserId"):
            raise DouyinError("USER_NOT_FOUND", f"未解析出 sec_user_id：{s}")
        return {"input": s, **profile}

    if s.startswith("MS4wLjAB"):
        return {"input": s, **fetch_profile(s, cookies)}
    if _UNIQUE_ID_RE.match(s):
        return {"input": s, **fetch_by_unique_id(s, cookies)}
    raise DouyinError("BAD_INPUT", "只认主页链接、分享链接或抖音号")
