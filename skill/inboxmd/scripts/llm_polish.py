#!/usr/bin/env python3
"""可选 LLM 排版与要点提炼（纯 Python 标准库实现）。

默认兼容智谱免费模型 glm-4-flash（https://open.bigmodel.cn/api/paas/v4），
也支持任意 OpenAI 兼容接口。LLM 完全非强制：未开启或未填 API Key 时自动降级为整洁的纯文本分段。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

ZHIPU_DEFAULT_BASE = "https://open.bigmodel.cn/api/paas/v4"
ZHIPU_DEFAULT_MODEL = "glm-4-flash"

_PROOFREAD_RE = re.compile(r"^\s*>\s*\*{0,2}ASR\s*校对\*{0,2}\s*[：:]\s*(.+?)\s*$", re.IGNORECASE)


def fallback_paragraphs(text: str, max_len: int = 180) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    if "\n\n" in raw:
        return raw
    sents = re.findall(r"[^。！？!?…\n]+[。！？!?…]+|[^。！？!?…\n]+", raw)
    paras: list[str] = []
    buf = ""
    for s in sents:
        s = s.strip()
        if not s:
            continue
        if buf and len(buf) + len(s) > max_len:
            paras.append(buf)
            buf = s
        else:
            buf += s
    if buf:
        paras.append(buf)
    return "\n\n".join(paras) if paras else raw


def _strip_fence(raw: str) -> str:
    s = str(raw or "").lstrip("\ufeff").strip()
    m = re.match(r"^```[A-Za-z0-9_-]*[ \t]*\r?\n?([\s\S]*?)\r?\n?```$", s)
    return m.group(1).strip() if m else s


def _plain_len(text: str) -> int:
    return len(re.sub(r"[\s#*>`~_\-\[\]()|]+|[，。！？、；：“”‘’（）,.!?;:'\"…—]", "", str(text or "")))


def _chat(
    messages: list[dict[str, str]],
    *,
    base_url: str,
    api_key: str,
    model: str,
    as_json: bool = False,
    max_tokens: int = 2048,
    temperature: float = 0.2,
    timeout: int = 90,
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    body: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if as_json:
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        except urllib.error.HTTPError as exc:
            last_err = exc
            if 400 <= exc.code < 500 and exc.code != 429:
                raise
            time.sleep(1.5 * (2**attempt))
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(1.5 * (2**attempt))
    raise RuntimeError(f"LLM 请求失败：{last_err}")


def _split_chunks(text: str, max_chars: int = 2500) -> list[str]:
    s = str(text or "").strip()
    if not s:
        return []
    if len(s) <= max_chars:
        return [s]
    pieces: list[str] = []
    for line in re.split(r"\n+", s):
        line = line.strip()
        if not line:
            continue
        if len(line) <= max_chars:
            pieces.append(line)
            continue
        for sen in re.findall(r"[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+", line):
            sen = sen.strip()
            while len(sen) > max_chars:
                pieces.append(sen[:max_chars])
                sen = sen[max_chars:]
            if sen:
                pieces.append(sen)
    chunks: list[str] = []
    cur = ""
    for p in pieces:
        if cur and len(cur) + len(p) + 1 > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def polish_transcript(raw_text: str, llm_cfg: dict | None) -> dict:
    """对转写文本执行可选大模型排版和提炼。未配置或失败时平滑降级，绝不中断主流程。"""
    raw = str(raw_text or "").strip()
    fallback = {
        "used_llm": False,
        "title": "",
        "summary": "",
        "points": [],
        "flow": [],
        "body": fallback_paragraphs(raw),
    }
    if not raw or not llm_cfg:
        return fallback
    if llm_cfg.get("enabled") is False:
        return fallback

    api_key = str(llm_cfg.get("api_key") or os.environ.get("LLM_API_KEY") or "").strip()
    base_url = str(llm_cfg.get("base_url") or ZHIPU_DEFAULT_BASE).strip()
    model = str(llm_cfg.get("model") or ZHIPU_DEFAULT_MODEL).strip()
    if not api_key or not base_url or not model:
        return fallback

    # 1. 全文易读排版
    out_parts: list[str] = []
    proof_notes: list[str] = []
    any_llm_ok = False
    for chunk in _split_chunks(raw, max_chars=2500):
        prompt = (
            "请把下面这段语音转写原文整理排版成易读的 Markdown 正文。要求：\n"
            "1. 补齐标点符号，按口语逻辑和意群合理断句分段，适当使用 **加粗** 突出关键判断、列表整理并列项（不要添加小标题）。\n"
            "2. 保留原意、全部信息和说话风格，不要删减内容、不要改写成书面总结。\n"
            "3. 遇到明显的 ASR 错字或术语错误时修正，并在末尾用一行 `> **ASR 校对**：原词 → 修正` 简洁列出（无修正就不写）。\n"
            "4. 直接输出 Markdown 正文，不要开场白，不要用代码块包裹。\n\n原文：\n"
            + chunk
        )
        try:
            content = _chat(
                [{"role": "user", "content": prompt}],
                base_url=base_url,
                api_key=api_key,
                model=model,
                as_json=False,
                max_tokens=4096,
                temperature=0.25,
            )
            cleaned = _strip_fence(content)
            body_lines: list[str] = []
            for line in cleaned.splitlines():
                m = _PROOFREAD_RE.match(line)
                if m:
                    for item in re.split(r"[；;]+", m.group(1)):
                        item = item.strip()
                        if item and item not in proof_notes:
                            proof_notes.append(item)
                else:
                    body_lines.append(line)
            body = "\n".join(body_lines).strip()
            rlen, olen = _plain_len(chunk), _plain_len(body)
            if not body or (rlen >= 40 and (olen < rlen * 0.65 or olen > rlen * 1.45)):
                out_parts.append(fallback_paragraphs(chunk))
            else:
                out_parts.append(body)
                any_llm_ok = True
        except Exception:
            out_parts.append(fallback_paragraphs(chunk))

    merged_body = "\n\n".join(p for p in out_parts if p) or fallback_paragraphs(raw)
    if proof_notes:
        merged_body += "\n\n> **ASR 校对**：" + "；".join(proof_notes)

    # 2. 摘要 / 要点 / 短标题
    title, summary, points, flow = "", "", [], []
    enrich_prompt = (
        "你在帮我把一条视频转写整理入库。只输出 JSON 对象，不要任何解释：\n"
        '{"title":"10-15字短标题","summary":"一到两句话摘要","points":["3-5条要点，关键结论用**加粗**"],'
        '"flow":["3-6个具体主题节点标签，不足3个给空数组"]}\n\n内容：\n'
        + raw[:6000]
    )
    try:
        raw_json = _chat(
            [{"role": "user", "content": enrich_prompt}],
            base_url=base_url,
            api_key=api_key,
            model=model,
            as_json=True,
            max_tokens=1024,
            temperature=0.2,
        )
        data = json.loads(_strip_fence(raw_json))
        if isinstance(data, dict):
            title = str(data.get("title") or "").strip()
            summary = str(data.get("summary") or "").strip()
            if isinstance(data.get("points"), list):
                points = [str(x).strip() for x in data["points"] if str(x).strip()][:5]
            if isinstance(data.get("flow"), list):
                flow = [str(x).strip() for x in data["flow"] if str(x).strip()][:6]
            any_llm_ok = True
    except Exception:
        pass

    return {
        "used_llm": any_llm_ok,
        "title": title,
        "summary": summary,
        "points": points,
        "flow": flow,
        "body": merged_body,
    }
