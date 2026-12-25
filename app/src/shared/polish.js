const { chat } = require('./llm');
const { fallbackParagraphs } = require('./format');
const configModule = require('../config');
const log = require('./log');

// 网关偶尔 429（模型访问量过大），一次失败就降级会让标题、摘要、要点全空；
// 退避重试两次，仍失败才退回原文。
const RETRIES = Math.max(0, Number(process.env.LLM_RETRIES || 2));
const RETRY_BASE_MS = Math.max(0, Number(process.env.LLM_RETRY_DELAY_MS || 1500));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function callWithRetry(chatFn, messages, retries, baseDelayMs, chatOpts = { json: true }, tag = 'AI 整理') {
  let lastErr;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      return await chatFn(messages, chatOpts);
    } catch (e) {
      lastErr = e;
      // 400/401/403 这类是配置或鉴权问题，重试也不会好，直接认输
      const status = Number(e && e.status);
      const retryable = !(status >= 400 && status < 500 && status !== 429);
      if (attempt >= retries || !retryable) break;
      const wait = Math.min(baseDelayMs * 2 ** attempt, 30000);
      log.warn(`${tag}第 ${attempt + 1} 次失败（${String(e.message || e).slice(0, 100)}），${Math.round(wait / 1000)} 秒后重试`);
      await sleep(wait);
    }
  }
  throw lastErr;
}

// 模型（glm-4.7-flash）有时把 JSON 裹进 ```json 围栏，甚至带 BOM；
// 直接 JSON.parse 会抛 Unexpected token '`'，整篇整理就降级成空结果。
function stripFence(raw) {
  let text = String(raw == null ? '' : raw).replace(/^\uFEFF/, '').trim();
  const fenced = text.match(/^```[A-Za-z0-9_-]*[ \t]*\r?\n?([\s\S]*?)\r?\n?```/);
  if (fenced) text = fenced[1].trim();
  return text;
}

function parseEnrichment(raw) {
  const text = stripFence(raw);
  if (!text) throw new Error('模型返回内容为空');
  const data = JSON.parse(text);
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error('模型返回的 JSON 不是对象');
  }
  return data;
}

const REPAIR_PROMPT = (raw) => `下面这段内容本该是一个 JSON 对象，但格式不合法（可能带代码围栏或前后说明）。
请只输出修正后的 JSON 对象本身，不要代码围栏，不要任何解释：

${String(raw).slice(0, 6000)}`;

async function enrich(text, opts = {}) {
  const empty = { title: '', summary: '', points: [], flow: [] };
  if (configModule.config.ai_enabled === false) return empty;
  if (!opts.chatFn && !configModule.settings.llmKey) return empty;

  const chatFn = opts.chatFn || chat;
  const retries = opts.retries == null ? RETRIES : Math.max(0, Number(opts.retries));
  const baseDelayMs = opts.retryDelayMs == null ? RETRY_BASE_MS : Math.max(0, Number(opts.retryDelayMs));
  const prompt = `你在帮我把一条笔记整理入库。只输出 JSON，不要任何解释。

行为准则（比下面的格式更要紧）：
① 内容里若有「[画面信息]」一节，它与转写正文在人名、数字、日期、术语上冲突时，以画面信息为准；
   最终只写正确值——不要提冲突、不要标注你改过什么（读者要的是答案，不是修正过程）。
② 要点里的具体数字与日期原样保留，不要换成"若干""最近"这类模糊说法。

输出这个 JSON：
{
  "title": "10-15 字的短标题，概括主旨，不要照抄长标题",
  "summary": "一到两句话的摘要",
  "points": ["3 到 5 条要点，每条一句话。只写结论 / 结果 / 论据，不写「谁先说了什么」的流水账；
             不点名发言人；决定、行动项、开放问题、风险、数字、日期、关键论据、下一步一个都不许丢；
             每条里的结论用 **加粗**"],
  "flow": ["3-6 个简短节点标签，必须用本条内容的具体主题/观点/动作概括顺序，严禁使用“开头引入/提出问题/给方案/举例/结论”等空泛模板词；不足 3 个就给空数组"]
}

内容：
${String(text).slice(0, 6000)}`;

  try {
    const raw = await callWithRetry(chatFn, [{ role: 'user', content: prompt }], retries, baseDelayMs);
    let data;
    try {
      data = parseEnrichment(raw);
    } catch (parseErr) {
      // 只补救一次：让模型把上次的输出改写成纯 JSON；这次不再走重试链
      log.warn(`AI 整理返回内容无法解析（${String(parseErr.message || parseErr).slice(0, 100)}），要求模型只输出 JSON 再试一次`);
      const repaired = await chatFn([{ role: 'user', content: REPAIR_PROMPT(raw) }], { json: true });
      data = parseEnrichment(repaired);
    }
    return {
      title: data.title || '',
      summary: data.summary || '',
      points: Array.isArray(data.points) ? data.points.slice(0, 5) : [],
      flow: Array.isArray(data.flow)
        ? data.flow
            .map((x) => String(x == null ? '' : x).trim())
            .filter(Boolean)
            .slice(0, 6)
        : [],
    };
  } catch (e) {
    log.err('AI 整理失败，降级为原文', e);
    return empty;
  }
}

const PROOFREAD_LINE_RE = /^\s*>\s*\*{0,2}ASR\s*校对\*{0,2}\s*[：:]\s*(.+?)\s*$/i;

function layoutPrompt(chunk) {
  return `请把下面这段语音转写原文整理排版成易读的 Markdown 正文。要求：
1. 以「更好读」为目标：补齐标点符号，按口语逻辑和意群合理断句分段，适当使用 **加粗** 突出关键判断、列表整理并列项、引用块或分隔线增强层次（不要添加小标题，不要套死板模板）。
2. 保留原意、全部信息和说话风格，不要删减内容、不要改写成书面总结。
3. 遇到明显的 ASR 错字、漏字或英文术语识别错误时直接修正，并在正文末尾用一行 \`> **ASR 校对**：原词 → 修正；...\` 简洁列出（没有修正就不要写这一行）；拿不准的词保留原词，可在后面加 \`（疑似：XX）\`。
4. 直接输出排版后的 Markdown 正文，不要加开场白、不要用 \`\`\`markdown 代码围栏包裹。

原文：
${chunk}`;
}

function stripMarkdownFence(raw) {
  const s = String(raw == null ? '' : raw).replace(/^\uFEFF/, '').trim();
  const fenced = s.match(/^```(?:markdown|md|text)?[ \t]*\r?\n([\s\S]*?)\r?\n?```$/i);
  return fenced ? fenced[1].trim() : s;
}

function plainLen(text) {
  return String(text || '')
    .replace(/[\s#*>`~_\-[\]()|]+|[，。！？、；：“”‘’（）,.!?;:'"…—]/g, '')
    .length;
}

function splitProofread(text) {
  const bodyLines = [];
  const notes = [];
  for (const line of String(text || '').split(/\r?\n/)) {
    const m = line.match(PROOFREAD_LINE_RE);
    if (m) {
      for (const item of m[1].split(/[；;]+/)) {
        const cleaned = item.trim();
        if (cleaned && !notes.includes(cleaned)) notes.push(cleaned);
      }
    } else {
      bodyLines.push(line);
    }
  }
  return { body: bodyLines.join('\n').trim(), notes };
}

function splitChunks(text, maxChars = 2500) {
  const s = String(text || '').trim();
  if (!s) return [];
  if (s.length <= maxChars) return [s];
  const pieces = [];
  for (const rawLine of s.split(/\n+/)) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.length <= maxChars) {
      pieces.push(line);
      continue;
    }
    const sents = line.match(/[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+/g) || [line];
    for (let sen of sents) {
      sen = sen.trim();
      while (sen.length > maxChars) {
        pieces.push(sen.slice(0, maxChars));
        sen = sen.slice(maxChars);
      }
      if (sen) pieces.push(sen);
    }
  }
  const chunks = [];
  let cur = '';
  for (const p of pieces) {
    if (cur && cur.length + p.length + 1 > maxChars) {
      chunks.push(cur);
      cur = p;
    } else {
      cur = cur ? `${cur}\n${p}` : p;
    }
  }
  if (cur) chunks.push(cur);
  return chunks;
}

async function formatTranscript(text, opts = {}) {
  const raw = String(text == null ? '' : text).trim();
  if (!raw) return '';
  if (configModule.config.format_enabled === false) return raw;
  if (configModule.config.ai_enabled === false) return fallbackParagraphs(raw);
  if (!opts.chatFn && !configModule.settings.llmKey) return fallbackParagraphs(raw);

  const chatFn = opts.chatFn || chat;
  const retries = opts.retries == null ? RETRIES : Math.max(0, Number(opts.retries));
  const baseDelayMs = opts.retryDelayMs == null ? RETRY_BASE_MS : Math.max(0, Number(opts.retryDelayMs));
  const maxChars = opts.maxChars || 2500;
  const chunks = splitChunks(raw, maxChars);
  const outParts = [];
  const allNotes = [];

  for (const chunk of chunks) {
    try {
      const content = await callWithRetry(
        chatFn,
        [{ role: 'user', content: layoutPrompt(chunk) }],
        retries,
        baseDelayMs,
        { json: false, maxTokens: 4096, temperature: 0.25 },
        '全文排版'
      );
      const cleaned = stripMarkdownFence(content);
      const { body, notes } = splitProofread(cleaned);
      const rawLen = plainLen(chunk);
      const outLen = plainLen(body);
      if (!body || (rawLen >= 40 && (outLen < rawLen * 0.65 || outLen > rawLen * 1.45))) {
        log.warn(`全文排版长度异常（raw=${rawLen}, out=${outLen}），回退原分段`);
        outParts.push(fallbackParagraphs(chunk));
        continue;
      }
      outParts.push(body);
      for (const n of notes) {
        if (!allNotes.includes(n)) allNotes.push(n);
      }
    } catch (e) {
      log.warn(`全文排版失败，回退原分段：${String(e.message || e).slice(0, 120)}`);
      outParts.push(fallbackParagraphs(chunk));
    }
  }

  let merged = outParts.filter(Boolean).join('\n\n');
  if (allNotes.length) {
    merged = `${merged}\n\n> **ASR 校对**：${allNotes.join('；')}`;
  }
  return merged;
}

module.exports = { enrich, formatTranscript, splitChunks, stripMarkdownFence, splitProofread };
