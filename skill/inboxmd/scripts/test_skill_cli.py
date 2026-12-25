#!/usr/bin/env python3
"""InboxMD Skill CLI 单元测试（离线可跑，验证初始化、安装基线、多收藏夹三模式与无 LLM 降级）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import inboxmd_cli  # noqa: E402
import llm_polish  # noqa: E402


class SkillCliTests(unittest.TestCase):
    def test_init_and_parse_multi_folder_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            out_dir = root / "inbox"
            rc = inboxmd_cli.main(
                [
                    "--config",
                    str(cfg_path),
                    "init",
                    "--output-dir",
                    str(out_dir),
                    "--folder",
                    "学习:both",
                    "--folder",
                    "素材:video_only",
                    "--folder",
                    "纯听:transcript_only",
                    "--asr-provider",
                    "dashscope",
                    "--asr-api-key",
                    "sk-ds-test",
                ]
            )
            self.assertEqual(rc, 0)
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["poll_minutes"], 30)
            self.assertEqual(cfg["asr"]["model"], "qwen-audio-3.1-asr-flash-filetrans")
            self.assertEqual(cfg["llm"]["model"], "glm-4-flash")
            self.assertEqual(cfg["llm"]["enabled"], False)
            self.assertEqual(
                cfg["folders"],
                [
                    {"name": "学习", "mode": "both"},
                    {"name": "素材", "mode": "video_only"},
                    {"name": "纯听", "mode": "transcript_only"},
                ],
            )

    def test_baseline_and_three_mode_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            out_dir = root / "inbox"
            cookie_file = root / "douyin_cookies.txt"
            cookie_file.write_text("dummy", encoding="utf-8")

            cfg = {
                "output_dir": str(out_dir),
                "douyin_cookies": str(cookie_file),
                "poll_minutes": 30,
                "max_per_round": 10,
                "folders": [
                    {"name": "双开", "mode": "both"},
                    {"name": "只下视频", "mode": "video_only"},
                    {"name": "只转文字", "mode": "transcript_only"},
                ],
                "asr": {"provider": "dashscope", "api_key": "sk-test"},
                "llm": {"enabled": False},
            }
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            phase = {"stage": "baseline"}

            def fake_list(folder_name, folder_id, ck, page_limit):
                ids = {"双开": "f1", "只下视频": "f2", "只转文字": "f3"}
                if phase["stage"] == "baseline":
                    return {
                        "folder": {"collects_id": ids[folder_name], "name": folder_name},
                        "items": [{"aweme_id": f"old_{ids[folder_name]}", "desc": "历史旧视频", "is_video": True}],
                    }
                return {
                    "folder": {"collects_id": ids[folder_name], "name": folder_name},
                    "items": [
                        {"aweme_id": f"new_{ids[folder_name]}", "desc": f"{folder_name}新视频 #测试", "is_video": True},
                        {"aweme_id": f"old_{ids[folder_name]}", "desc": "历史旧视频", "is_video": True},
                    ],
                }

            asr_called = []

            def fake_fetch(*, url, platform, work, keep_video):
                vid = url.split("/")[-1]
                mp4 = work / f"{vid}.mp4"
                mp4.write_bytes(b"fake-mp4-data")
                return {
                    "id": vid,
                    "title": f"标题-{vid}",
                    "author": "测试博主",
                    "desc": f"简介-{vid} #效率",
                    "file": str(mp4),
                    "audio_file": "",
                    "probe": {"duration_label": "1:20", "resolution": "720x1280"},
                }

            def fake_transcribe(src, asr_cfg):
                asr_called.append(Path(src).name)
                return {"text": "这是第一句转写文本。这是第二句转写文本。", "via": "dashscope:qwen-audio-3.1-asr-flash-filetrans"}

            # 1. 基线阶段：不下载也不转写历史视频
            r_base = inboxmd_cli.run_sync(cfg, cfg_path, baseline_only=True, list_fn=fake_list)
            self.assertTrue(r_base["ok"])
            self.assertEqual(r_base["processed"], 0)
            self.assertEqual(len(asr_called), 0)

            # 2. 增量阶段：三种模式各自生效
            phase["stage"] = "delta"

            def proc(*, url, mode, folder_label):
                return inboxmd_cli.process_single_video(
                    url=url,
                    mode=mode,
                    cfg=cfg,
                    cfg_path=cfg_path,
                    folder_label=folder_label,
                    fetcher=fake_fetch,
                    transcriber=fake_transcribe,
                )

            r_sync = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=fake_list, process_fn=proc)
            self.assertTrue(r_sync["ok"])
            self.assertEqual(r_sync["processed"], 3)
            # video_only 严禁调用 ASR，所以 ASR 只调用了 2 次（both + transcript_only）
            self.assertEqual(len(asr_called), 2)

            items_by_mode = {f["mode"]: f["items"][0] for f in r_sync["folders"]}
            # both: 既有视频又有 md
            self.assertTrue(Path(items_by_mode["both"]["video_file"]).is_file())
            self.assertTrue(Path(items_by_mode["both"]["note_file"]).is_file())
            # video_only: 有视频无 md
            self.assertTrue(Path(items_by_mode["video_only"]["video_file"]).is_file())
            self.assertEqual(items_by_mode["video_only"]["note_file"], "")
            # transcript_only: 有 md 无视频
            self.assertEqual(items_by_mode["transcript_only"]["video_file"], "")
            self.assertTrue(Path(items_by_mode["transcript_only"]["note_file"]).is_file())

            # 3. 再次同步：全部已去重，不再重复处理
            r_again = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=fake_list, process_fn=proc)
            self.assertEqual(r_again["processed"], 0)

    def test_llm_polish_optional_fallback(self):
        res = llm_polish.polish_transcript("第一句。第二句。", {"enabled": False})
        self.assertFalse(res["used_llm"])
        self.assertIn("第一句。", res["body"])

        res2 = llm_polish.polish_transcript("第一句。第二句。", {"enabled": True, "api_key": ""})
        self.assertFalse(res2["used_llm"])

    def test_model_typo_guard_and_copy_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            src_cookie = root / "upload_temp.txt"
            src_cookie.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

            rc = inboxmd_cli.main(
                [
                    "--config",
                    str(cfg_path),
                    "init",
                    "--douyin-cookies",
                    str(src_cookie),
                    "--copy-cookies",
                    "--asr-provider",
                    "dashscope",
                    "--asr-model",
                    "qwen-audio-3.1-asr-flash-transcription",
                    "--asr-api-key",
                    "sk-test",
                ]
            )
            self.assertEqual(rc, 0)
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["asr"]["model"], "qwen-audio-3.1-asr-flash-filetrans")
            copied = Path(cfg["douyin_cookies"])
            self.assertEqual(copied, (root / "douyin_cookies.txt").resolve())
            self.assertTrue(copied.is_file())
            self.assertNotEqual(copied, src_cookie.resolve())

    def test_media_prep_ffmpeg_probe_fallback(self):
        from unittest import mock

        media_prep = inboxmd_cli.media_prep
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "fake.mp4"
            sample.write_bytes(b"0" * 1024)
            fake_stderr = (
                "  Duration: 00:01:23.45, start: 0.000000, bitrate: 500 kb/s\n"
                "  Stream #0:0: Video: h264 (High), yuv420p, 720x1280, 30 fps\n"
                "  Stream #0:1: Audio: aac (LC), 44100 Hz, stereo, fltp, 128 kb/s\n"
            )
            fake_proc = mock.Mock(returncode=1, stdout="", stderr=fake_stderr)
            with mock.patch.object(media_prep, "_resolve_ffprobe", return_value=""), \
                 mock.patch.object(media_prep.subprocess, "run", return_value=fake_proc):
                info = media_prep.probe_media(sample)
            self.assertEqual(info["duration_label"], "1:23")
            self.assertEqual(info["resolution"], "720x1280")
            self.assertEqual(info["video_codec"], "h264")
            self.assertEqual(info["fps"], 30.0)
            self.assertEqual(info["audio_codec"], "aac")
            self.assertEqual(info["audio_sample_rate"], 44100)
            self.assertEqual(info["audio_channels"], 2)
            self.assertEqual(info["audio_bitrate"], 128000)


if __name__ == "__main__":
    unittest.main()
