#!/usr/bin/env python3
"""B站取流侧车：交给 yutto 只下音频，输出契约与抖音侧车保持一致。

为什么只要音频
--------------
整条链路后面是 ffmpeg 抽 wav → ASR，视频画面用不上；
只下音频能把下载量压到原来的十分之一左右，长视频也不必为了转写等整段视频。

用法
----
    python3 fetch.py --url <B站链接 | b23.tv 短链> --out <输出文件> [--cookies <Netscape cookie 文件>]

输出
----
stdout 最后一行是 JSON（前面可能有日志，调用方取最后一行即可）：

    成功 {"ok": true, "bvid": "...", "title": "...", "author": "...", "desc": "...", "file": "..."}
    失败 {"ok": false, "reason": "NEED_COOKIE|NO_VIDEO|DL_TIMEOUT|DL_NET|DL_FAIL", "detail": "..."}

reason 直接对应 index.js receiptFor 里的分支键，不要另起名字。
title/author/desc 来自 B站 view 接口：拿不到就留空，不影响取流。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

YUTTO = os.environ.get("YUTTO_BIN", "yutto")
FFMPEG = os.environ.get("FFMPEG_BIN", "ffmpeg")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
VIEW_API = "https://api.bilibili.com/x/web-interface/view"
VIEW_TIMEOUT = 8
BV_RE = re.compile(r"BV[0-9A-Za-z]{10,12}")
AV_RE = re.compile(r"(?:/video/)?av(\d+)", re.IGNORECASE)

# Node 侧给 600s，这里先超时，好让失败原因能正常打成 JSON 而不是被直接杀掉
YUTTO_TIMEOUT = int(os.environ.get("YUTTO_TIMEOUT_SEC", "540"))

# ffmpeg 合并失败时 yutto 会留下未封装的 _audio.m4s，所以扩展名要多认一个
MEDIA_EXT = {".m4a", ".m4s", ".aac", ".mp3", ".flac", ".mp4", ".mkv", ".mov"}

LOGIN_HINTS = ("需要登录", "登录后", "大会员", "充电专属", "权限不足", "没有权限", "账号未登录", "-101")
GONE_HINTS = ("不存在", "已删除", "不可见", "无 data 域", "啥都木有", "地区限制", "该稿件")
NET_HINTS = ("403", "412", "风控", "请求失败", "网络", "timed out", "timeout", "连接")


class FetchError(Exception):
    """带 reason 的失败：reason 是回执文案的键，detail 只给人看。"""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def load_auth(path: str | None) -> str:
    """Netscape cookie 文件 -> `SESSDATA=..; bili_jct=..`。

    只挑 bilibili 域的条目，免得把同一个 jar 里的抖音 cookie 也塞给 yutto。
    优先 .bilibili.com：jar 里常同时有 .bilibili.cn 等同名键，混用会拿错账号。
    也容忍直接粘一行 cookie 的写法。文件缺失或读不动就返回空串（匿名取流）。
    """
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
    """yutto 的退出码不可靠（合并失败也可能 exit 0），成败一律以文件为准，这里只判原因。"""
    lowered = text.lower()
    if any(h in text for h in LOGIN_HINTS):
        return "NEED_COOKIE"
    if any(h in text for h in GONE_HINTS):
        return "NO_VIDEO"
    if any(h.lower() in lowered for h in NET_HINTS):
        return "DL_NET"
    return "DL_FAIL"


def flat(text: object) -> str:
    """标题/简介里的换行折成空格——标题会被当成 md 文件名用。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def resolve_ids(url: str, auth: str) -> tuple[str, str]:
    """从链接里抠 bvid / aid；b23.tv 短链先跟一次跳转（最终地址或页面里再找）。"""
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
    """拿原生标题 / UP主 / 简介。接口不通或没权限就返回空表，绝不阻断取流。"""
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


def pick_media(out_path: Path, subpath: str) -> Path | None:
    """优先取约定路径；没有就退回同目录下同前缀的媒体文件（多为 ffmpeg 没跑成的 .m4s）。"""
    if out_path.is_file() and out_path.stat().st_size > 0:
        return out_path
    candidates = [
        p
        for p in out_path.parent.glob(f"{subpath}*")
        if p.is_file() and p.suffix.lower() in MEDIA_EXT and p.stat().st_size > 0
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def download(url: str, out_path: Path, auth: str) -> str:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # -tp 决定输出文件名：用 --out 的名字，保证最终落点就是调用方要的路径
    subpath = out_path.stem or "bilibili"
    # 上一轮的残留不能被当成本轮结果
    out_path.unlink(missing_ok=True)

    cmd = [
        YUTTO,
        url,
        "--audio-only",
        "-aq",
        "30232",  # 128k 足够 ASR；没有这档时 yutto 自己降/升档
        "--output-format-audio-only",
        "m4a",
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
        FFMPEG,
    ]
    if auth:
        cmd += ["--auth", auth]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=YUTTO_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise FetchError("DL_TIMEOUT", f"yutto 超过 {YUTTO_TIMEOUT}s 还没下完")

    log = f"{proc.stdout}\n{proc.stderr}".strip()
    if proc.returncode != 0:
        raise FetchError(classify(log), log[-1500:] or f"yutto 退出码 {proc.returncode}")

    found = pick_media(out_path, subpath)
    if not found:
        raise FetchError("DL_FAIL", f"yutto 报告成功但没留下音频文件：{log[-800:]}")
    return str(found.resolve())


def main() -> int:
    parser = argparse.ArgumentParser(description="B站取流侧车（只下音频）")
    parser.add_argument("--url", required=True, help="B站视频链接或 b23.tv 短链")
    parser.add_argument("--out", required=True, help="音频落盘路径")
    parser.add_argument("--cookies", default=None, help="Netscape 格式 cookie 文件（可选）")
    args = parser.parse_args()

    auth = load_auth(args.cookies)
    try:
        meta = fetch_meta(args.url.strip(), auth)
        file = download(args.url.strip(), Path(args.out), auth)
    except FetchError as exc:
        print(f"[bilibili] {exc.reason}: {exc.detail}", file=sys.stderr)
        print(json.dumps({"ok": False, "reason": exc.reason, "detail": exc.detail}, ensure_ascii=False))
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "bvid": meta.get("bvid", ""),
                "title": meta.get("title", ""),
                "author": meta.get("author", ""),
                "desc": meta.get("desc", ""),
                "file": file,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
