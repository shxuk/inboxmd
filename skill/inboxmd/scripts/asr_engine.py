#!/usr/bin/env python3
"""InboxMD Skill 独立音频转写引擎（纯 Python 标准库实现云端调用，无额外 HTTP 依赖）。

支持三种转写模式：
1. dashscope（推荐云端）：直连阿里云百炼 qwen-audio-3.1-asr-flash-filetrans 异步文件转写，无需自建垫片；
2. local（完全免费离线）：使用 sherpa-onnx 运行本地 SenseVoice int8 模型（纯 CPU 可跑，速度较慢），
   或连接已部署的本地 SenseVoice HTTP 服务；
3. openai（通用兼容）：任意 OpenAI 兼容 /audio/transcriptions 接口，支持自动切片。
"""
from __future__ import annotations

import array
import base64
import glob
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

DASHSCOPE_DEFAULT_BASE = "https://dashscope.aliyuncs.com"
DASHSCOPE_DEFAULT_MODEL = "qwen-audio-3.1-asr-flash-filetrans"
DASHSCOPE_MODEL_ALIASES = {
    "qwen-audio-3.1-asr-flash-transcription": DASHSCOPE_DEFAULT_MODEL,
    "qwen-audio-3.1-asr-flash-transcribe": DASHSCOPE_DEFAULT_MODEL,
    "qwen-audio-3.1-asr-flash": DASHSCOPE_DEFAULT_MODEL,
}
DASHSCOPE_MAX_SEG_BYTES = 15 * 1024 * 1024  # DashScope data URI 解码上限 20MB，留足余量
DASHSCOPE_SEG_SECONDS = 2100


def normalize_dashscope_model(model: str | None) -> str:
    raw = str(model or "").strip()
    if not raw:
        return DASHSCOPE_DEFAULT_MODEL
    return DASHSCOPE_MODEL_ALIASES.get(raw.lower(), raw)

SENSEVOICE_MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSEVOICE_URLS = (
    f"https://hf-mirror.com/csukuangfj/{SENSEVOICE_MODEL_NAME}/resolve/main/{SENSEVOICE_MODEL_NAME}.tar.bz2",
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSEVOICE_MODEL_NAME}.tar.bz2",
)


class AsrError(Exception):
    pass


def resolve_ffmpeg() -> str:
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin and shutil.which(env_bin):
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
    return ""


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 120,
) -> dict:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise AsrError(f"HTTP {exc.code}: {body}") from exc
    except Exception as exc:
        raise AsrError(f"网络请求失败：{exc}") from exc
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise AsrError(f"接口返回非 JSON：{raw[:240]}") from exc


def _normalize_dashscope_base(base_url: str) -> str:
    b = str(base_url or DASHSCOPE_DEFAULT_BASE).strip().rstrip("/")
    b = re.sub(r"/compatible-mode/v1$", "", b, flags=re.IGNORECASE)
    b = re.sub(r"/v1$", "", b, flags=re.IGNORECASE)
    return b or DASHSCOPE_DEFAULT_BASE


def _split_aac_for_dashscope(src_path: str | Path, outdir: Path, ffmpeg: str) -> list[Path]:
    seconds = DASHSCOPE_SEG_SECONDS
    for _ in range(4):
        for old in outdir.glob("seg_*.m4a"):
            old.unlink(missing_ok=True)
        pattern = str(outdir / "seg_%04d.m4a")
        cmd = [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src_path),
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "48k",
            "-f",
            "segment",
            "-segment_time",
            str(seconds),
            "-reset_timestamps",
            "1",
            "-segment_format",
            "mp4",
            pattern,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise AsrError("ffmpeg 音频切分失败：" + (proc.stderr or "").strip()[-300:])
        files = sorted(outdir.glob("seg_*.m4a"))
        if not files:
            raise AsrError("ffmpeg 未产出音频分片，视频可能没有音轨")
        biggest = max(f.stat().st_size for f in files)
        if biggest <= DASHSCOPE_MAX_SEG_BYTES or (len(files) == 1 and biggest <= int(DASHSCOPE_MAX_SEG_BYTES * 1.1)):
            return files
        seconds = max(30, int(seconds * DASHSCOPE_MAX_SEG_BYTES / biggest * 0.85))
    raise AsrError("音频体积超出 DashScope 分片上限")


def transcribe_dashscope(
    media_path: str | Path,
    *,
    api_key: str,
    model: str = DASHSCOPE_DEFAULT_MODEL,
    base_url: str = DASHSCOPE_DEFAULT_BASE,
    poll_interval: float = 1.5,
    max_wait_sec: int = 1800,
    max_retry: int = 2,
) -> str:
    key = str(api_key or "").strip()
    if not key:
        raise AsrError("未配置阿里云百炼 API Key（asr.api_key / DASHSCOPE_API_KEY）")
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise AsrError("未找到 ffmpeg，无法抽取音频进行转写")

    base = _normalize_dashscope_base(base_url)
    use_model = normalize_dashscope_model(model)

    with tempfile.TemporaryDirectory(prefix="inboxmd-ds-") as tmpdir:
        segments = _split_aac_for_dashscope(media_path, Path(tmpdir), ffmpeg)
        texts: list[str] = []
        for seg in segments:
            raw = seg.read_bytes()
            data_uri = "data:audio/mp4;base64," + base64.b64encode(raw).decode("ascii")
            payload = json.dumps(
                {
                    "model": use_model,
                    "input": {"file_urls": [data_uri]},
                    "parameters": {},
                },
                ensure_ascii=False,
            ).encode("utf-8")

            last_err: Exception | None = None
            seg_text = ""
            for attempt in range(max_retry + 1):
                try:
                    submit = _http_json(
                        f"{base}/api/v1/services/audio/asr/transcription",
                        method="POST",
                        headers={
                            "Authorization": f"Bearer {key}",
                            "Content-Type": "application/json",
                            "X-DashScope-Async": "enable",
                        },
                        data=payload,
                        timeout=180,
                    )
                    task_id = (submit.get("output") or {}).get("task_id")
                    if not task_id:
                        raise AsrError(f"DashScope 未返回 task_id：{json.dumps(submit, ensure_ascii=False)[:240]}")

                    deadline = time.time() + max_wait_sec
                    while time.time() < deadline:
                        status_body = _http_json(
                            f"{base}/api/v1/tasks/{task_id}",
                            headers={"Authorization": f"Bearer {key}"},
                            timeout=60,
                        )
                        out = status_body.get("output") or {}
                        st = out.get("task_status")
                        if st == "SUCCEEDED":
                            results = out.get("results") or []
                            t_url = results[0].get("transcription_url") if results else None
                            if not t_url:
                                raise AsrError("DashScope 任务成功但缺少 transcription_url")
                            doc = _http_json(t_url, timeout=120)
                            seg_text = "".join(str(t.get("text") or "") for t in (doc.get("transcripts") or [])).strip()
                            break
                        if st == "FAILED":
                            raise AsrError(f"DashScope 转写任务失败：{json.dumps(out, ensure_ascii=False)[:300]}")
                        time.sleep(poll_interval)
                    else:
                        raise AsrError("DashScope 转写任务轮询超时")
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt < max_retry:
                        time.sleep(1.5 * (attempt + 1))
            if last_err is not None:
                raise AsrError(str(last_err))
            if seg_text:
                texts.append(seg_text)
        result = "".join(texts).strip()
        if not result:
            raise AsrError("转写结果为空（视频可能没有语音轨）")
        return result


def _multipart_upload(url: str, *, fields: dict[str, str], file_field: str, file_path: Path, headers: dict[str, str], timeout: int) -> dict:
    boundary = f"----InboxMDBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    chunks.append(f"--{boundary}\r\n".encode())
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_path.read_bytes())
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(chunks)
    req_headers = {**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"}
    return _http_json(url, method="POST", headers=req_headers, data=body, timeout=timeout)


def _split_wav_segments(media_path: str | Path, outdir: Path, ffmpeg: str, chunk_sec: int) -> list[Path]:
    if chunk_sec <= 0:
        out = outdir / "seg_0000.wav"
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(media_path), "-vn", "-ar", "16000", "-ac", "1", "-f", "wav", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not out.is_file():
            raise AsrError("ffmpeg 抽音频失败：" + (proc.stderr or "").strip()[-240:])
        return [out]

    pattern = str(outdir / "seg_%04d.wav")
    cmd = [
        ffmpeg,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(media_path),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_sec),
        "-reset_timestamps",
        "1",
        pattern,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise AsrError("ffmpeg 切片失败：" + (proc.stderr or "").strip()[-240:])
    files = sorted(outdir.glob("seg_*.wav"))
    if not files:
        raise AsrError("ffmpeg 未产出音频分片，视频可能没有音轨")
    return files


def transcribe_openai(
    media_path: str | Path,
    *,
    api_key: str,
    base_url: str,
    model: str,
    chunk_sec: int = 300,
    timeout: int = 300,
) -> str:
    key = str(api_key or "").strip()
    base = str(base_url or "").strip().rstrip("/")
    use_model = str(model or "").strip()
    if not key or not base or not use_model:
        raise AsrError("OpenAI 兼容 ASR 缺少 api_key / base_url / model")
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise AsrError("未找到 ffmpeg，无法抽取音频")

    endpoint = f"{base}/audio/transcriptions"
    with tempfile.TemporaryDirectory(prefix="inboxmd-oai-") as tmpdir:
        segs = _split_wav_segments(media_path, Path(tmpdir), ffmpeg, max(0, int(chunk_sec)))
        texts: list[str] = []
        for seg in segs:
            res = _multipart_upload(
                endpoint,
                fields={"model": use_model},
                file_field="file",
                file_path=seg,
                headers={"Authorization": f"Bearer {key}"},
                timeout=timeout,
            )
            t = str(res.get("text") or "").strip()
            if t:
                texts.append(t)
        joined = "".join(texts).strip()
        if not joined:
            raise AsrError("转写结果为空（视频可能没有语音轨）")
        return joined


def find_sensevoice_files(model_dir: str | Path) -> tuple[Path, Path] | None:
    root = Path(model_dir)
    if not root.exists():
        return None
    candidates = [root, root / SENSEVOICE_MODEL_NAME]
    for d in candidates:
        tokens = d / "tokens.txt"
        for mname in ("model.int8.onnx", "model.onnx"):
            model = d / mname
            if model.is_file() and tokens.is_file():
                return model, tokens
    return None


def download_local_sensevoice(model_dir: str | Path, custom_url: str = "") -> dict:
    dest = Path(model_dir).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    existing = find_sensevoice_files(dest)
    if existing:
        return {"ok": True, "already_installed": True, "model": str(existing[0]), "tokens": str(existing[1])}

    urls = [custom_url.strip()] if custom_url.strip() else list(SENSEVOICE_URLS)
    archive = dest / f"{SENSEVOICE_MODEL_NAME}.tar.bz2"
    last_err = ""
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "InboxMD/1.0"})
            with urllib.request.urlopen(req, timeout=45) as resp, archive.open("wb") as out:
                shutil.copyfileobj(resp, out, length=1 << 20)
            with tarfile.open(archive, "r:bz2") as tf:
                tf.extractall(dest)
            archive.unlink(missing_ok=True)
            found = find_sensevoice_files(dest)
            if found:
                return {"ok": True, "already_installed": False, "source": url, "model": str(found[0]), "tokens": str(found[1])}
        except Exception as exc:
            last_err = f"{url} -> {exc}"
            archive.unlink(missing_ok=True)
    raise AsrError(f"下载本地 SenseVoice 模型失败：{last_err}")


def _read_wav_mono_f32(wav_path: Path) -> tuple[int, list[float]]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise AsrError(f"仅支持 16-bit PCM WAV，当前 sampwidth={sampwidth}")
    pcm = array.array("h")
    pcm.frombytes(frames)
    if channels > 1:
        pcm = pcm[::channels]
    scale = 1.0 / 32768.0
    return sr, [s * scale for s in pcm]


def transcribe_local(
    media_path: str | Path,
    *,
    model_dir: str | Path,
    local_url: str = "",
    num_threads: int = 4,
) -> str:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise AsrError("未找到 ffmpeg，无法抽取音频进行本地转写")

    # 若用户配置了外部本地 HTTP 转写服务（例如 Docker SenseVoice），优先走它
    if local_url:
        base = local_url.strip().rstrip("/")
        with tempfile.TemporaryDirectory(prefix="inboxmd-lochttp-") as tmpdir:
            wav = _split_wav_segments(media_path, Path(tmpdir), ffmpeg, chunk_sec=0)[0]
            res = _multipart_upload(
                f"{base}/transcribe",
                fields={},
                file_field="file",
                file_path=wav,
                headers={},
                timeout=600,
            )
            text = str(res.get("text") or "").strip()
            if text:
                return text
            raise AsrError("本地 HTTP 转写服务返回空文本")

    found = find_sensevoice_files(model_dir)
    if not found:
        raise AsrError(
            f"未检测到本地免费模型（目录：{model_dir}）。请先运行：python3 scripts/inboxmd_cli.py bootstrap --local-asr"
        )
    try:
        import sherpa_onnx  # type: ignore
    except ImportError as exc:
        raise AsrError("未安装 sherpa-onnx，请运行：pip install sherpa-onnx") from exc

    model_file, tokens_file = found
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_file),
        tokens=str(tokens_file),
        num_threads=max(1, int(num_threads)),
        use_itn=True,
        provider="cpu",
    )

    with tempfile.TemporaryDirectory(prefix="inboxmd-local-") as tmpdir:
        # 本地 CPU 按 25 秒切片，既控内存也兼容 SenseVoice 最佳窗长
        segs = _split_wav_segments(media_path, Path(tmpdir), ffmpeg, chunk_sec=25)
        parts: list[str] = []
        for seg in segs:
            sr, samples = _read_wav_mono_f32(seg)
            if not samples:
                continue
            stream = recognizer.create_stream()
            stream.accept_waveform(sr, samples)
            recognizer.decode_stream(stream)
            text = str(getattr(stream.result, "text", "") or "").strip()
            if text:
                parts.append(text)
        joined = "".join(parts).strip()
        if not joined:
            raise AsrError("本地模型转写结果为空（视频可能没有语音轨）")
        return joined


def transcribe(media_path: str | Path, asr_cfg: dict, *, default_model_dir: str | Path) -> dict:
    provider = str(asr_cfg.get("provider") or "local").strip().lower()
    if provider == "dashscope":
        api_key = str(asr_cfg.get("api_key") or os.environ.get("DASHSCOPE_API_KEY") or os.environ.get("ASR_API_KEY") or "").strip()
        model = normalize_dashscope_model(asr_cfg.get("model"))
        base_url = str(asr_cfg.get("base_url") or DASHSCOPE_DEFAULT_BASE).strip()
        text = transcribe_dashscope(media_path, api_key=api_key, model=model, base_url=base_url)
        return {"text": text, "via": f"dashscope:{model}"}

    if provider == "local":
        model_dir = Path(asr_cfg.get("model_dir") or default_model_dir).expanduser()
        local_url = str(asr_cfg.get("local_url") or "").strip()
        num_threads = int(asr_cfg.get("num_threads") or 4)
        text = transcribe_local(media_path, model_dir=model_dir, local_url=local_url, num_threads=num_threads)
        return {"text": text, "via": "local:sensevoice"}

    if provider == "openai":
        api_key = str(asr_cfg.get("api_key") or os.environ.get("ASR_API_KEY") or "").strip()
        base_url = str(asr_cfg.get("base_url") or "").strip()
        model = str(asr_cfg.get("model") or "whisper-1").strip()
        chunk_sec = int(asr_cfg.get("chunk_sec") if asr_cfg.get("chunk_sec") is not None else 300)
        text = transcribe_openai(media_path, api_key=api_key, base_url=base_url, model=model, chunk_sec=chunk_sec)
        return {"text": text, "via": f"openai:{model}"}

    raise AsrError(f"不支持的 ASR provider：{provider}（可选 dashscope / local / openai）")
