#!/usr/bin/env python3
"""抖音取流侧车：给一条抖音链接，算齐两个签名，把视频下到本地。

背景
----
2026-09-09 起，抖音的 /aweme/v1/web/aweme/detail/ 要求**两个**签名：

    a_bogus                 少了它，连 uifid 那一关都过不去
    x-secsdk-web-signature  md5(f"{uifid}_{timestamp}_{SALT}_{query}")

只带前者必被 403 挡回（"Blocked by ArgusSecurityPlugin Uifid Not Found"）。
yt-dlp 只实现了前者，于是整条下载链路失效——而且它把这个 403 报成
"fresh cookies"，看起来像 cookie 过期（本项目的 NEED_COOKIE 就是这么来的）。

这个脚本两个签名都算齐（签名实现见同目录 abogus.py / sm3.py / websign.py，
出处与许可证见 PROVENANCE.md），拿到真实 play_addr 后直接下载。
视频抽音频、转写都还是走原有的 ffmpeg / ASR 链路，这里只负责"取流"这一段。

用法
----
    python3 fetch.py --url <抖音链接 | aweme_id> --out <输出文件> [--cookies <Netscape cookie 文件>]

输出
----
stdout 最后一行是 JSON（前面可能有日志，调用方取最后一行即可）：

    成功 {"ok": true, "aweme_id": "...", "title": "...", "author": "...", "desc": "...", "file": "..."}
    失败 {"ok": false, "reason": "NEED_COOKIE|NO_VIDEO|DL_TIMEOUT|DL_NET|DL_FAIL", "detail": "..."}

reason 直接对应 index.js receiptFor 里的分支键，不要另起名字。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from abogus import ABogus  
import websign  

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
DETAIL_API = "https://www.douyin.com/aweme/v1/web/aweme/detail/?"
HTTP_TIMEOUT = 25
DOWNLOAD_TIMEOUT = 120
RETRY_ATTEMPTS = 2
RETRY_DELAY = 1.5

_ID_PATTERNS = (
    re.compile(r"/video/(\d{5,})"),
    re.compile(r"/note/(\d{5,})"),
    re.compile(r"[?&]modal_id=(\d{5,})"),
    re.compile(r"/share/video/(\d{5,})"),
)
_BARE_ID = re.compile(r"^\d{5,}$")

class FetchError(Exception):
    """带 reason 的失败：reason 是回执文案的键，detail 只给人看。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail

def with_retry(fn, attempts: int = RETRY_ATTEMPTS, delay: float = RETRY_DELAY):
    """网络连接类异常退避重试一次：连接抖动（ConnectionReset 等）不该直接算失败。
    HTTP 状态错误是服务端明确回应，不重试；超时也不重试（耗时太长，交给上层）。"""
    for attempt in range(attempts):
        try:
            return fn()
        except urllib.error.HTTPError:
            raise
        except Exception:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay)

def flat(text: object) -> str:
    """标题/文案里的换行折成空格——它会被当成 md 的标题用。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()

def load_cookies(path: str | None) -> dict[str, str]:
    """Netscape cookie 文件 -> {名字: 值}。文件缺失或读不动时返回空表（后面会判成 NEED_COOKIE）。"""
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

def resolve_aweme_id(url: str, cookie_header: str) -> str | None:
    """从链接里抠 aweme_id；短链（v.douyin.com）先跟一次跳转，再从最终地址里抠。"""
    target = url.strip()
    if _BARE_ID.match(target):
        return target
    for pattern in _ID_PATTERNS:
        found = pattern.search(target)
        if found:
            return found.group(1)
    try:
        request = urllib.request.Request(target, headers={"User-Agent": UA, "Cookie": cookie_header})
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            final = response.geturl()
    except Exception:
        return None
    for pattern in _ID_PATTERNS:
        found = pattern.search(final)
        if found:
            return found.group(1)
    return None

def build_params(aweme_id: str) -> dict[str, str]:
    """detail 接口的固定参数表。数值是照平台自己的页面抄的，别随手改。"""
    return {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
        "aweme_id": aweme_id,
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

def to_pairs(query: str) -> list[tuple[str, str]]:
    """拆成 k=v 并 UNQUOTE——签名层会按自己的规则重新序列化一次，两边必须同源。"""
    pairs: list[tuple[str, str]] = []
    for part in query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        pairs.append((urllib.parse.unquote(name), urllib.parse.unquote(value)))
    return pairs

def fetch_detail(aweme_id: str, cookies: dict[str, str], cookie_header: str) -> dict:
    """打 detail 接口，返回 aweme_detail。签名链见模块文档。"""
    uifid = websign.pick_uifid(cookies)
    if not uifid:
        raise FetchError("NEED_COOKIE", "cookie 里没有 uifid——这份 cookie 没有登录态，或已过期")

    query = urllib.parse.urlencode(build_params(aweme_id))
    bogus = ABogus(UA).get_value(query)
    with_bogus = query + "&a_bogus=" + urllib.parse.quote(bogus, safe="")

    pairs = to_pairs(with_bogus)
    verify_fp = cookies.get(websign.VERIFY_FP_COOKIE)
    if verify_fp:
        for name in websign.VERIFY_FP_PARAMS:
            pairs.append((name, verify_fp))
    signed_query, _signature, headers = websign.sign(pairs, uifid)

    request_headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Cookie": cookie_header,
    }
    request_headers.update(headers)

    def _request():
        request = urllib.request.Request(DETAIL_API + signed_query, headers=request_headers)
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return response.status, response.read()

    try:
        status, body = with_retry(_request)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    except Exception as exc:
        reason = "DL_TIMEOUT" if "timed out" in str(exc).lower() else "DL_NET"
        raise FetchError(reason, f"detail 接口请求失败：{type(exc).__name__}: {exc}") from exc

    if status != 200:
        snippet = body[:200].decode("utf-8", "ignore")
        raise FetchError("DL_FAIL", f"detail 接口 HTTP {status}：{snippet}")

    try:
        data = json.loads(body)
    except Exception as exc:
        raise FetchError("DL_FAIL", f"detail 返回不是 JSON：{exc}") from exc

    detail = data.get("aweme_detail")
    if not detail:

        why = (data.get("filter_detail") or {}).get("filter_reason") or ""
        raise FetchError("NO_VIDEO", f"拿不到 aweme_detail（视频可能已删除或不可见）{why}")
    return detail

def pick_play_url(detail: dict) -> str:
    urls = ((detail.get("video") or {}).get("play_addr") or {}).get("url_list") or []
    if not urls:
        raise FetchError("NO_VIDEO", "这条没有可下载的播放地址（可能是图文，不是视频）")
    return urls[0]

def download(play_url: str, out_path: str, cookie_header: str) -> None:
    """把播放地址下到 out_path。播放地址是带签名的临时 CDN 链接，必须紧跟 detail 之后用。"""
    def _once():
        request = urllib.request.Request(
            play_url,
            headers={"User-Agent": UA, "Referer": "https://www.douyin.com/", "Cookie": cookie_header},
        )
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            with open(out_path, "wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)

    try:
        with_retry(_once)
    except urllib.error.HTTPError as exc:
        raise FetchError("DL_FAIL", f"下载播放地址 HTTP {exc.code}") from exc
    except Exception as exc:
        reason = "DL_TIMEOUT" if "timed out" in str(exc).lower() else "DL_NET"
        raise FetchError(reason, f"下载播放地址失败：{type(exc).__name__}: {exc}") from exc
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise FetchError("DL_FAIL", "下载完成但文件是空的")

def main() -> int:
    parser = argparse.ArgumentParser(description="抖音取流侧车")
    parser.add_argument("--url", required=True, help="抖音链接或 aweme_id")
    parser.add_argument("--out", required=True, help="视频落盘路径")
    parser.add_argument("--cookies", default=None, help="Netscape 格式 cookie 文件")
    args = parser.parse_args()

    cookies = load_cookies(args.cookies)
    cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())

    try:
        aweme_id = resolve_aweme_id(args.url, cookie_header)
        if not aweme_id:
            raise FetchError("DL_FAIL", f"从链接里认不出 aweme_id：{args.url[:120]}")

        detail = fetch_detail(aweme_id, cookies, cookie_header)
        play_url = pick_play_url(detail)

        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        download(play_url, args.out, cookie_header)
    except FetchError as exc:
        print(f"[douyin] {exc.reason}: {exc.detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": exc.reason, "detail": exc.detail}, ensure_ascii=False))
        return 1

    author = (detail.get("author") or {}).get("nickname") or ""
    print(
        json.dumps(
            {
                "ok": True,
                "aweme_id": aweme_id,
                "title": flat(detail.get("desc")),
                "author": flat(author),
                "desc": flat(detail.get("desc")),
                "file": os.path.abspath(args.out),
            },
            ensure_ascii=False,
        )
    )
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
