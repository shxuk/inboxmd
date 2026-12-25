const fs = require('fs');
const path = require('path');

const configModule = require('../config');
const { settings } = configModule;
const log = require('./log');
const { isDashScopeConfig } = require('./dashscope_asr');

const CHAT_TIMEOUT_MS = Math.max(10000, Number(process.env.LLM_TIMEOUT_MS || 60000));
// 长音频异步转写耗时较长，默认 15 分钟
const TRANSCRIBE_TIMEOUT_MS = Math.max(60000, Number(process.env.ASR_TIMEOUT_MS || 900000));

function trimBase(url) {
  return String(url || '').trim().replace(/\/+$/, '');
}

function llmProvider() {
  const sec = (configModule.config && configModule.config.llm) || {};
  return {
    baseUrl: trimBase(sec.base_url),
    model: String(sec.model || '').trim(),
    visionModel: String(sec.vision_model || '').trim(),
    apiKey: settings.llmKey,
  };
}

function asrProvider() {
  const sec = (configModule.config && configModule.config.asr) || {};
  const baseUrl = trimBase(sec.base_url);
  const model = String(sec.model || '').trim();
  const explicit = String(sec.provider || '').trim().toLowerCase();
  const provider = explicit || (isDashScopeConfig({ baseUrl, model }) ? 'dashscope' : 'openai');
  return {
    provider,
    baseUrl,
    model,
    apiKey: settings.asrKey,
  };
}

async function postJson(url, apiKey, body) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), CHAT_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${apiKey}`,
      },
      body: JSON.stringify(body),
      signal: ctrl.signal,
    });
    const text = await res.text();
    if (!res.ok) {
      const err = new Error(`HTTP ${res.status} ${text.slice(0, 200)}`);
      err.status = res.status;
      throw err;
    }
    return JSON.parse(text);
  } finally {
    clearTimeout(timer);
  }
}

async function chat(messages, { json = false, maxTokens = 1024, temperature = 0.2 } = {}) {
  const p = llmProvider();
  if (!p.baseUrl || !p.apiKey || !p.model) {
    throw new Error('llm 未配置：检查 LLM_API_KEY 与 config.json 的 llm 段');
  }
  const body = {
    model: p.model,
    messages,
    max_tokens: maxTokens,
    temperature,
  };
  if (json) body.response_format = { type: 'json_object' };
  const data = await postJson(`${p.baseUrl}/chat/completions`, p.apiKey, body);
  return data?.choices?.[0]?.message?.content || '';
}

let visionWarned = false;

async function chatWithImage(prompt, imagePath) {
  const p = llmProvider();
  if (!p.visionModel) {
    if (!visionWarned) {
      visionWarned = true;
      log.warn('未配置视觉模型（llm.vision_model），图片识别跳过');
    }
    return '';
  }
  if (!p.baseUrl || !p.apiKey) {
    throw new Error('llm 未配置：检查 LLM_API_KEY 与 config.json 的 llm 段');
  }

  const b64 = fs.readFileSync(imagePath).toString('base64');
  const ext = (path.extname(imagePath) || '.jpg').replace('.', '') || 'jpeg';
  const dataUrl = `data:image/${ext};base64,${b64}`;

  const body = {
    model: p.visionModel,
    messages: [
      {
        role: 'user',
        content: [
          { type: 'image_url', image_url: { url: dataUrl } },
          { type: 'text', text: prompt },
        ],
      },
    ],
  };
  const data = await postJson(`${p.baseUrl}/chat/completions`, p.apiKey, body);
  return data?.choices?.[0]?.message?.content || '';
}

async function transcribe(audioPath) {
  const p = asrProvider();
  if (!p.baseUrl || !p.apiKey || !p.model) {
    throw new Error('asr 未配置：检查 ASR_API_KEY 与 config.json 的 asr 段');
  }

  const buf = fs.readFileSync(audioPath);
  const form = new FormData();
  form.append('model', p.model);
  form.append('file', new Blob([buf]), path.basename(audioPath));

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TRANSCRIBE_TIMEOUT_MS);
  try {
    const res = await fetch(`${p.baseUrl}/audio/transcriptions`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${p.apiKey}` },
      body: form,
      signal: ctrl.signal,
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`HTTP ${res.status} ${text.slice(0, 200)}`);
    return (JSON.parse(text).text || '').trim();
  } finally {
    clearTimeout(timer);
  }
}

module.exports = { chat, chatWithImage, transcribe, llmProvider, asrProvider };
