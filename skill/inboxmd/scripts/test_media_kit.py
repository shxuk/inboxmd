#!/usr/bin/env python3
"""media_kit 离线单元测试（无需网络与 Cookie；有 ffmpeg 时加测转码/抽音轨/自动分片）。"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parent
if str(KIT_DIR) not in sys.path:
    sys.path.insert(0, str(KIT_DIR))

import bilibili_core  # noqa: E402
import cli  # noqa: E402
import douyin_core  # noqa: E402
import media_prep  # noqa: E402


def check(cond: bool, label: str) -> None:
    if not cond:
        raise AssertionError(f"FAIL: {label}")
    print(f"  ok  {label}")


def _test_stream_selection() -> None:
    video = {
        "width": 1080,
        "height": 1920,
        "play_addr": {"url_list": ["http://fallback/orig.mp4"]},
        "bit_rate": [
            {
                "gear_name": "adapt_720_dash",
                "format": "dash",
                "bit_rate": 2000000,
                "is_h265": 0,
                "play_addr": {"width": 720, "height": 1280, "url_list": ["http://dash/720.m4s"]},
            },
            {
                "gear_name": "normal_720_hevc",
                "format": "mp4",
                "bit_rate": 1500000,
                "is_h265": 1,
                "play_addr": {"width": 720, "height": 1280, "url_list": ["http://cdn/720_hevc.mp4"]},
            },
            {
                "gear_name": "normal_720_h264",
                "format": "mp4",
                "bit_rate": 1200000,
                "is_h265": 0,
                "play_addr": {"width": 720, "height": 1280, "url_list": ["http://cdn/720_h264_1.mp4", "http://cdn/720_h264_2.mp4"]},
            },
            {
                "gear_name": "normal_1080_h264",
                "format": "mp4",
                "bit_rate": 3200000,
                "is_h265": 0,
                "play_addr": {"width": 1080, "height": 1920, "url_list": ["http://cdn/1080_h264.mp4"]},
            },
            {
                "gear_name": "normal_540_h264",
                "format": "mp4",
                "bit_rate": 600000,
                "is_h265": 0,
                "play_addr": {"width": 576, "height": 1024, "url_list": ["http://cdn/540_h264.mp4"]},
            },
        ],
    }

    ai_urls = douyin_core.select_video_urls(video, gear="ai")
    check(ai_urls[0] == "http://cdn/720_h264_1.mp4", "select_video_urls(ai): 跳过 dash，优先 720p H.264")
    check("http://dash/720.m4s" not in ai_urls, "select_video_urls(ai): 不混入无音轨 dash")
    check("http://fallback/orig.mp4" in ai_urls, "select_video_urls(ai): 保留兜底 play_addr")

    lowest_urls = douyin_core.select_video_urls(video, gear="lowest")
    check(lowest_urls[0] == "http://cdn/540_h264.mp4", "select_video_urls(lowest): 选中最低码率 mp4")

    highest_urls = douyin_core.select_video_urls(video, gear="highest")
    check(highest_urls[0] == "http://cdn/1080_h264.mp4", "select_video_urls(highest): 选中最高分辨率 H.264")

    # 若无 720p，则选 1080p 而非 540p
    no_720 = {"bit_rate": [g for g in video["bit_rate"] if "720" not in g["gear_name"]]}
    check(
        douyin_core.select_video_urls(no_720, gear="ai")[0] == "http://cdn/1080_h264.mp4",
        "select_video_urls(ai): 缺 720p 时回退 1080p",
    )


def _test_download_retry_and_fallback() -> None:
    payload = os.urandom(65536)
    state = {"flaky_hits": 0, "range_hits": 0, "range_header": ""}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):
            if self.path == "/fail404":
                self.send_response(404)
                self.end_headers()
                return
            if self.path == "/flaky":
                state["flaky_hits"] += 1
                if state["flaky_hits"] == 1:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    # 故意只发一半断开，触发 IncompleteRead 重试
                    self.wfile.write(payload[:10000])
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/range":
                state["range_hits"] += 1
                rng = self.headers.get("Range")
                if state["range_hits"] == 1:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload[:20000])
                    return
                state["range_header"] = str(rng or "")
                start = int(str(rng).split("=")[1].split("-")[0]) if rng and "=" in rng else 0
                rest = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                self.send_header("Content-Length", str(len(rest)))
                self.end_headers()
                self.wfile.write(rest)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "video.mp4"
            # 第一个 URL 404，第二个 URL 首次半截中断后重试成功
            douyin_core.download(
                [f"http://127.0.0.1:{port}/fail404", f"http://127.0.0.1:{port}/flaky"],
                out,
                {},
                attempts=2,
                timeout=10,
            )
            check(out.read_bytes() == payload, "download: 404 CDN 轮换 + 半截中断重试后文件完整")
            check(not out.with_name("video.mp4.part").exists(), "download: 原子落盘后不留 .part")
            check(state["flaky_hits"] == 2, "download: flaky URL 确实重试了一次")

            # 验证 206 Range 断点续传
            out2 = Path(tmp) / "range.mp4"
            douyin_core.download(f"http://127.0.0.1:{port}/range", out2, {}, attempts=2, timeout=10)
            check(state["range_header"] == "bytes=20000-", "download: 断线重试携带 Range: bytes=20000-")
            check(out2.read_bytes() == payload, "download: 206 续传拼接完整无损")
    finally:
        server.shutdown()
        server.server_close()


def _test_parsers_and_cookies() -> None:
    check(douyin_core.resolve_aweme_id("7722454794220178715") == "7722454794220178715", "resolve_aweme_id: 裸 ID")
    check(
        douyin_core.resolve_aweme_id("https://www.douyin.com/video/7722454794220178715?foo=1") == "7722454794220178715",
        "resolve_aweme_id: /video/ 链接",
    )
    check(cli.detect_platform("https://www.bilibili.com/video/BV1GJ411x7h7") == "bilibili", "detect_platform: B站")
    check(cli.detect_platform("https://b23.tv/abc123") == "bilibili", "detect_platform: b23 短链")
    check(cli.detect_platform("https://v.douyin.com/abc/") == "douyin", "detect_platform: 抖音短链")
    check(cli.detect_platform("7722454794220178715") == "douyin", "detect_platform: 抖音裸 ID")

    check(bilibili_core.classify("需要登录才能观看") == "NEED_COOKIE", "bilibili.classify: NEED_COOKIE")
    check(bilibili_core.classify("该稿件已删除") == "NO_VIDEO", "bilibili.classify: NO_VIDEO")
    check(bilibili_core.classify("HTTP 403 風控") == "DL_NET", "bilibili.classify: DL_NET")

    with tempfile.TemporaryDirectory() as tmp:
        ck = Path(tmp) / "cookies.txt"
        ck.write_text(
            "#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t1900000000\tSESSDATA\tbili_val\n"
            ".douyin.com\tTRUE\t/\tTRUE\t1900000000\tsessionid\tdy_val\n",
            encoding="utf-8",
        )
        auth = bilibili_core.load_auth(str(ck))
        check("SESSDATA=bili_val" in auth and "sessionid" not in auth, "bilibili.load_auth: 仅保留 bilibili 域")
        dy_ck = douyin_core.load_cookies(str(ck))
        check(dy_ck.get("sessionid") == "dy_val", "douyin.load_cookies: 读取 Netscape cookie")


def _test_media_prep_with_ffmpeg() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("  skip media_prep ffmpeg 实测（当前环境无 ffmpeg/ffprobe）")
        return

    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        src = tmp_p / "synth.mp4"
        # 生成 3 秒合成测试视频（先尝试 libx265 测试 HEVC->H.264 转码；无 libx265 则用 libx264 测试直通）
        enc = "libx265"
        r = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=640x360:rate=15",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3",
                "-c:v",
                enc,
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(src),
            ],
            capture_output=True,
        )
        used_hevc = r.returncode == 0
        if not used_hevc:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=3:size=640x360:rate=15",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=3",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(src),
                ],
                check=True,
                capture_output=True,
            )

        out = tmp_p / "prepared.mp4"
        # max_mb 设很小以触发自动分片测试
        res = media_prep.prepare_ai_media(
            src,
            out_video=out,
            extract_audio=True,
            max_mb=0.01,
            target_clip_mb=0.005,
            extra_meta={"platform": "test"},
        )
        check(res["ok"] is True and res["ai_ready"] is True, "media_prep: 流水线返回 ok/ai_ready")
        check(res["probe"]["video_codec"] == "h264", "media_prep: 输出视频编码为 h264")
        if used_hevc:
            check(res["transcoded"] is True, "media_prep: HEVC 自动触发转码")
        check(Path(res["audio_file"]).is_file(), "media_prep: 生成高保真原声 .m4a")
        aprobe = media_prep.probe_media(res["audio_file"])
        check(aprobe.get("audio_sample_rate", 0) >= 44100 and aprobe.get("audio_channels") == 2, "media_prep: 原声保持 >=44.1kHz 双声道")
        check(Path(res["meta_file"]).is_file(), "media_prep: 写入 .meta.json")
        meta = json.loads(Path(res["meta_file"]).read_text(encoding="utf-8"))
        check(meta["ai_ready"] is True and meta["source"]["platform"] == "test", "media_prep: meta.json 结构完整")
        check(len(res["clips"]) >= 1, "media_prep: 超限视频自动切分")


def _test_douyin_favorites() -> None:
    import io
    from contextlib import redirect_stdout, redirect_stderr

    orig_req = douyin_core._signed_request
    calls: list[tuple[str, dict, str]] = []

    def fake_req(api: str, params: dict, cookies: dict, referer: str = ""):
        calls.append((api, dict(params), referer))
        if api == douyin_core.COLLECTS_LIST_API:
            if params.get("cursor") == "0":
                return json.dumps({
                    "status_code": 0,
                    "has_more": True,
                    "cursor": 1,
                    "collects_list": [
                        {"collects_id_str": "111", "collects_name": "默认", "total_number": 5, "system_type": 0, "status": 0},
                        {"collects_id_str": "222", "collects_name": "下载", "total_number": 2, "system_type": 0, "status": 0},
                    ],
                })
            return json.dumps({
                "status_code": 0,
                "has_more": False,
                "cursor": 2,
                "collects_list": [
                    {"collects_id_str": "222", "collects_name": "下载", "total_number": 2, "system_type": 0, "status": 0},
                    {"collects_id_str": "333", "collects_name": "AI素材", "total_number": 1, "system_type": 0, "status": 0},
                ],
            })
        if api == douyin_core.COLLECTS_VIDEO_API:
            if params.get("cursor") == "0":
                return json.dumps({
                    "status_code": 0,
                    "has_more": 1,
                    "cursor": 20,
                    "aweme_list": [
                        {
                            "aweme_id": "1002",
                            "desc": "新视频",
                            "create_time": 200,
                            "aweme_type": 0,
                            "author": {"nickname": "甲"},
                            "video": {"duration": 10000, "play_addr": {"url_list": ["http://cdn/1002.mp4"]}},
                        },
                        {
                            "aweme_id": "1001",
                            "desc": "旧图文",
                            "create_time": 100,
                            "aweme_type": 68,
                            "author": {"nickname": "乙"},
                            "video": {"duration": 0},
                        },
                    ],
                })
            return json.dumps({
                "status_code": 0,
                "has_more": 0,
                "cursor": 20,
                "aweme_list": [
                    {
                        "aweme_id": "1001",
                        "desc": "旧图文重复",
                        "create_time": 100,
                        "aweme_type": 68,
                        "author": {"nickname": "乙"},
                        "video": {"duration": 0},
                    },
                    {
                        "aweme_id": "1000",
                        "desc": "更旧视频",
                        "create_time": 50,
                        "aweme_type": 0,
                        "author": {"nickname": "丙"},
                        "video": {"duration": 5000, "play_addr": {"url_list": ["http://cdn/1000.mp4"]}},
                    },
                ],
            })
        raise AssertionError(f"unexpected api: {api}")

    douyin_core._signed_request = fake_req
    try:
        folders = douyin_core.list_collect_folders({"UIFID": "u"})
        check([f["collects_id"] for f in folders] == ["111", "222", "333"], "favorites: 分页枚举收藏夹并去重")
        check(calls[0][2] == douyin_core.COLLECTS_REFERER, "favorites: 请求带 COLLECTS_REFERER")

        hit = douyin_core.resolve_collect_folder(" 下载 ", {"UIFID": "u"})
        check(hit["collects_id"] == "222", "favorites: 按名精确命中收藏夹")

        try:
            douyin_core.resolve_collect_folder("不存在", {"UIFID": "u"})
            raise AssertionError("应抛 FOLDER_NOT_FOUND")
        except douyin_core.DouyinError as exc:
            check(exc.reason == "FOLDER_NOT_FOUND", "favorites: 未找到收藏夹抛 FOLDER_NOT_FOUND")

        vids = douyin_core.list_collect_videos("222", {"UIFID": "u"})
        check([v["aweme_id"] for v in vids] == ["1002", "1001", "1000"], "favorites: 夹内作品分页去重且保序")
        check(vids[0]["is_video"] is True and vids[1]["is_video"] is False, "favorites: 区分视频与图文")
        check(vids[1]["aweme_type"] == 68 and vids[0]["author"] == "甲", "favorites: _slim 字段与 aweme_type 完整")

        # 登录态失效检测（status_code=8 与 not_login_module）
        for body in (
            json.dumps({"status_code": 8, "status_msg": "用户未登录"}),
            json.dumps({"status_code": 0, "not_login_module": {"guide_login_tip_exist": True}}),
        ):
            douyin_core._signed_request = lambda *_a, _b=body, **_k: _b
            try:
                douyin_core.list_collect_folders({"UIFID": "u"})
                raise AssertionError("应抛 NEED_COOKIE")
            except douyin_core.DouyinError as exc:
                check(exc.reason == "NEED_COOKIE", "favorites: 登录态失效抛 NEED_COOKIE")

        # CLI JSON 契约测试
        douyin_core._signed_request = fake_req
        with tempfile.TemporaryDirectory() as tmp:
            ck = Path(tmp) / "c.txt"
            ck.write_text(".douyin.com\tTRUE\t/\tTRUE\t1900000000\tUIFID\ttest_uifid\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["favorites", "--platform", "douyin", "--cookies", str(ck), "--folder", "下载"])
            out = json.loads(buf.getvalue().strip().splitlines()[-1])
            check(rc == 0 and out["ok"] is True and out["folder"]["collects_id"] == "222", "cli favorites: 正常 JSON 契约")
            check(len(out["items"]) == 3, "cli favorites: 返回夹内全部作品")

            buf_err = io.StringIO()
            with redirect_stdout(buf_err), redirect_stderr(io.StringIO()):
                rc_err = cli.main(["favorites", "--platform", "douyin", "--cookies", str(ck), "--folder", "不存在"])
            out_err = json.loads(buf_err.getvalue().strip().splitlines()[-1])
            check(rc_err == 1 and out_err["ok"] is False and out_err["reason"] == "FOLDER_NOT_FOUND", "cli favorites: 错误 reason 透传")
    finally:
        douyin_core._signed_request = orig_req


def main() -> int:
    print("== media_kit 单元测试 ==")
    _test_stream_selection()
    _test_download_retry_and_fallback()
    _test_parsers_and_cookies()
    _test_douyin_favorites()
    _test_media_prep_with_ffmpeg()
    print("\nmedia_kit tests: all passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
