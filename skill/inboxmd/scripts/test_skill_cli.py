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

    def test_zero_key_local_defaults_and_init_baseline(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cookie_file = root / "douyin_cookies.txt"
            cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

            # 1. 0 Key 初始化默认走 local + 关闭 ai_media_prep + local 预算
            rc = inboxmd_cli.main(
                [
                    "--config",
                    str(cfg_path),
                    "init",
                    "--output-dir",
                    str(root / "inbox"),
                    "--douyin-cookies",
                    str(cookie_file),
                    "--folder",
                    "学习:both",
                ]
            )
            self.assertEqual(rc, 0)
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg["asr"]["provider"], "local")
            self.assertIs(cfg["ai_media_prep"], False)
            self.assertIs(cfg["llm"]["enabled"], False)
            self.assertEqual(cfg["max_per_round"], 3)
            self.assertEqual(cfg["round_budget_sec"], 1080)

            # 2. init --baseline 一步完成配置与打基线
            with mock.patch.object(
                inboxmd_cli,
                "run_sync",
                return_value={"ok": True, "has_new": False, "processed": 0, "folders": [{"folder": "学习", "baseline": True}]},
            ) as m_sync:
                rc2 = inboxmd_cli.main(
                    [
                        "--config",
                        str(cfg_path),
                        "init",
                        "--folder",
                        "学习:both",
                        "--baseline",
                    ]
                )
            self.assertEqual(rc2, 0)
            m_sync.assert_called_once()
            self.assertTrue(m_sync.call_args.kwargs.get("baseline_only"))

            # 3. 仅传入百炼 Key 时自动切换到 dashscope + 固化模型名
            rc3 = inboxmd_cli.main(
                [
                    "--config",
                    str(cfg_path),
                    "init",
                    "--asr-api-key",
                    "sk-upgrade-test",
                ]
            )
            self.assertEqual(rc3, 0)
            cfg3 = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg3["asr"]["provider"], "dashscope")
            self.assertEqual(cfg3["asr"]["model"], "qwen-audio-3.1-asr-flash-filetrans")

    def test_sync_lock_prevents_overlap_and_recovers_stale_lock(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cookie_file = root / "douyin_cookies.txt"
            cookie_file.write_text("dummy", encoding="utf-8")
            lock_path = root / "sync.lock"
            cfg = {
                "output_dir": str(root / "inbox"),
                "douyin_cookies": str(cookie_file),
                "folders": [{"name": "学习", "mode": "both"}],
                "asr": {"provider": "local"},
                "llm": {"enabled": False},
            }
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            list_calls = 0

            def fake_list(folder_name, folder_id, ck, page_limit):
                nonlocal list_calls
                list_calls += 1
                return {"folder": {"collects_id": "f1", "name": folder_name}, "items": []}

            # 1. 活跃锁（当前 PID）：直接跳过，不调用 list_fn
            lock_path.write_text(
                json.dumps({"pid": os.getpid(), "started_at": inboxmd_cli.now_iso(), "epoch": inboxmd_cli.time.time()}),
                encoding="utf-8",
            )
            res_busy = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=fake_list)
            self.assertTrue(res_busy["ok"])
            self.assertFalse(res_busy["has_new"])
            self.assertEqual(res_busy["skipped_reason"], "already_running")
            self.assertEqual(list_calls, 0)
            self.assertTrue(lock_path.is_file())

            # 2. 陈旧锁（过期时间戳）：自动清理并正常执行，结束后释放锁
            lock_path.write_text(
                json.dumps({"pid": os.getpid(), "started_at": "2020-01-01T00:00:00+08:00", "epoch": 1}),
                encoding="utf-8",
            )
            res_stale_time = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=fake_list)
            self.assertTrue(res_stale_time["ok"])
            self.assertEqual(list_calls, 1)
            self.assertFalse(lock_path.exists())

            # 3. 僵尸 PID 锁：自动清理并正常执行，结束后释放锁
            lock_path.write_text(
                json.dumps({"pid": 99999999, "started_at": inboxmd_cli.now_iso(), "epoch": inboxmd_cli.time.time()}),
                encoding="utf-8",
            )
            res_dead_pid = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=fake_list)
            self.assertTrue(res_dead_pid["ok"])
            self.assertEqual(list_calls, 2)
            self.assertFalse(lock_path.exists())

    def test_sync_pending_format_and_round_budget(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cookie_file = root / "douyin_cookies.txt"
            cookie_file.write_text("dummy", encoding="utf-8")

            cfg = {
                "output_dir": str(root / "inbox"),
                "douyin_cookies": str(cookie_file),
                "max_per_round": 5,
                "round_budget_sec": 1,
                "folders": [
                    {"name": "双开", "mode": "both"},
                    {"name": "只下视频", "mode": "video_only"},
                ],
                "asr": {"provider": "local"},
                "llm": {"enabled": False},
            }
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

            # 先建立基线
            def base_list(folder_name, folder_id, ck, page_limit):
                ids = {"双开": "f1", "只下视频": "f2"}
                return {"folder": {"collects_id": ids[folder_name], "name": folder_name}, "items": []}

            r_base = inboxmd_cli.run_sync(cfg, cfg_path, baseline_only=True, list_fn=base_list)
            self.assertTrue(r_base["ok"])
            self.assertFalse(r_base["has_new"])
            self.assertEqual(r_base["pending_format"], [])

            # 空轮询返回 has_new=False
            r_empty = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=base_list)
            self.assertFalse(r_empty["has_new"])
            self.assertEqual(r_empty["pending_format"], [])

            # 验证 pending_format 仅包含需要排版的笔记（both），不含 video_only
            def items_list(folder_name, folder_id, ck, page_limit):
                ids = {"双开": "f1", "只下视频": "f2"}
                if folder_name == "双开":
                    return {
                        "folder": {"collects_id": "f1", "name": "双开"},
                        "items": [
                            {"aweme_id": "a2", "desc": "第二条", "is_video": True},
                            {"aweme_id": "a1", "desc": "第一条", "is_video": True},
                        ],
                    }
                return {
                    "folder": {"collects_id": "f2", "name": "只下视频"},
                    "items": [{"aweme_id": "v1", "desc": "纯视频", "is_video": True}],
                }

            def fake_fetch(*, url, platform, work, keep_video):
                vid = url.split("/")[-1]
                mp4 = work / f"{vid}.mp4"
                mp4.write_bytes(b"mp4")
                return {
                    "id": vid,
                    "title": f"标题-{vid}",
                    "author": "作者",
                    "desc": "",
                    "file": str(mp4),
                    "audio_file": "",
                    "probe": {},
                }

            def fake_tr(src, asr_cfg):
                return {"text": "测试转写文本。", "via": "local:sensevoice"}

            def fake_proc_with_skip(*, url, mode, folder_label):
                return inboxmd_cli.process_single_video(
                    url=url,
                    mode=mode,
                    cfg=cfg,
                    cfg_path=cfg_path,
                    folder_label=folder_label,
                    skip_llm=True,
                    fetcher=fake_fetch,
                    transcriber=fake_tr,
                )

            # 第 1 条完成后模拟时间超过 round_budget_sec=1，触发提前收尾
            ticks = {"val": 0.0}

            def fake_mono():
                ticks["val"] += 2.0
                return ticks["val"]

            with mock.patch.object(inboxmd_cli.time, "monotonic", side_effect=fake_mono):
                r1 = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=items_list, process_fn=fake_proc_with_skip)
            self.assertTrue(r1["has_new"])
            self.assertEqual(r1["processed"], 1)
            self.assertTrue(r1["budget_reached"])
            self.assertEqual(len(r1["pending_format"]), 1)
            self.assertEqual(r1["pending_format"][0]["mode"], "both")
            self.assertTrue(Path(r1["pending_format"][0]["note_file"]).is_file())

            # 下一轮放宽预算，继续处理剩余的 a2（需排版）与 v1（video_only，不进 pending_format）
            cfg["round_budget_sec"] = 0
            r2 = inboxmd_cli.run_sync(cfg, cfg_path, list_fn=items_list, process_fn=fake_proc_with_skip)
            self.assertTrue(r2["has_new"])
            self.assertFalse(r2["budget_reached"])
            self.assertEqual(r2["processed"], 2)
            self.assertEqual(len(r2["pending_format"]), 1)
            self.assertEqual(r2["pending_format"][0]["title"], "标题-a2")

    def test_sensevoice_mirror_priority_and_local_default(self):
        from unittest import mock

        asr_engine = inboxmd_cli.asr_engine
        self.assertIn("hf-mirror.com", asr_engine.SENSEVOICE_URLS[0])
        self.assertIn("github.com", asr_engine.SENSEVOICE_URLS[1])

        with mock.patch.object(asr_engine, "transcribe_local", return_value="本地结果") as m_local, \
             mock.patch.object(asr_engine, "transcribe_dashscope") as m_ds:
            res = asr_engine.transcribe("fake.mp4", {}, default_model_dir="models/sensevoice")
        self.assertEqual(res, {"text": "本地结果", "via": "local:sensevoice"})
        m_local.assert_called_once()
        m_ds.assert_not_called()


if __name__ == "__main__":
    unittest.main()
