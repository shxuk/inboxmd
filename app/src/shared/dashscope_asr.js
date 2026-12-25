const fs = require('fs');
const path = require('path');

const { run } = require('./run');
const tmp = require('./tmp');
const log = require('./log');

const FFMPEG = process.env.FFMPEG_BIN || 'ffmpeg';
const DEFAULT_BASE = 'https://dashscope.aliyuncs.com';
const DEFAULT_MODEL = 'qwen-audio-3.1-asr-flash-filetrans';
const MODEL_ALIASES = {
  'qwen-audio-3.1-asr-flash-transcription': DEFAULT_MODEL,
  'qwen-audio-3.1-asr-flash-transcribe': DEFAULT_MODEL,
  'qwen-audio-3.1-asr-flash': DEFAULT_MODEL,
};

function normalizeModel(model) {
  const raw = String(model || '').trim();
  if (!raw) return DEFAULT_MODEL;
  return MODEL_ALIASES[raw.toLowerCase()] || raw;
}
// 20MB 是 DashScope 对解码后 data URI 的硬上限，留 25% 余量
const MAX_SEG_BYTES = Math.max(1024 * 1024, Number(process.env.DASHSCOPE_MAX_SEG_BYTES || 15 * 1024 * 1024));
const SEG_SECONDS = Math.max(60, Number(process.env.DASHSCOPE_SEG_SECONDS || 2100));
const POLL_INTERVAL_MS = Math.max(500, Number(process.env.DASHSCOPE_POLL_MS || 1500));
const TASK_MAX_WAIT_MS = Math.max(60000, Number(process.env.ASR_TIMEOUT_MS || 900000));
const SUBMIT_TIMEOUT_MS = Math.max(30000, Number(process.env.DASHSCOPE_SUBMIT_TIMEOUT_MS || 180000));
const MAX_RETRY = Math.max(0, Number(process.env.DASHSCOPE_MAX_RETRY || 2));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function isDashScopeConfig(cfg = {}) {
  const provider = String(cfg.provider || '').trim().toLowerCase();
  if (provider === 'dashscope') return true;
  if (provider === 'openai') return false;
  const base = String(cfg.baseUrl || cfg.base_url || '').toLowerCase();
  const model = String(cfg.model || '').toLowerCase();
  return base.includes('dashscope.aliyuncs.com') && (model.includes('filetrans') || model.includes('qwen-audio'));
}

function normalizeBase(baseUrl) {
  let b = String(baseUrl || DEFAULT_BASE).trim().replace(/\/+$/, '');
  b = b.replace(/\/compatible-mode\/v1$/i, '').replace(/\/v1$/i, '');
  return b || DEFAULT_BASE;
}

async function splitForDashScope(srcPath, outDir, opts = {}) {
  const runFn = opts.runFn || run;
  const maxBytes = opts.maxSegBytes || MAX_SEG_BYTES;
  let seconds = opts.segSeconds || SEG_SECONDS;

  for (let attempt = 0; attempt < 4; attempt++) {
    for (const f of fs.readdirSync(outDir)) {
      if (f.startsWith('seg_') && f.endsWith('.m4a')) {
        try {
          fs.unlinkSync(path.join(outDir, f));
        } catch {
          // ignore
        }
      }
    }
    const pattern = path.join(outDir, 'seg_%04d.m4a');
    await runFn(
      FFMPEG,
      [
        '-y',
        '-loglevel',
        'error',
        '-i',
        srcPath,
        '-vn',
        '-ar',
        '16000',
        '-ac',
        '1',
        '-c:a',
        'aac',
        '-b:a',
        '48k',
        '-f',
        'segment',
        '-segment_time',
        String(seconds),
        '-reset_timestamps',
        '1',
        '-segment_format',
        'mp4',
        pattern,
      ],
      { timeout: 600000 }
    );
    const files = fs
      .readdirSync(outDir)
      .filter((f) => f.startsWith('seg_') && f.endsWith('.m4a'))
      .sort()
      .map((f) => path.join(outDir, f));
    if (!files.length) throw new Error('ffmpeg 未产出任何音频分片，源文件可能没有音轨');
    const biggest = Math.max(...files.map((f) => fs.statSync(f).size));
    if (biggest <= maxBytes || (files.length === 1 && biggest <= maxBytes * 1.1)) {
      return files;
    }
    seconds = Math.max(30, Math.floor((seconds * maxBytes) / biggest * 0.85));
  }
  throw new Error('无法将音频切分到 DashScope 体积上限以内');
}

async function fetchJson(url, options, timeoutMs, fetchFn = fetch) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetchFn(url, { ...options, signal: ctrl.signal });
    const text = await res.text();
    if (!res.ok) throw new Error(`HTTP ${res.status} ${text.slice(0, 300)}`);
    return JSON.parse(text);
  } finally {
    clearTimeout(timer);
  }
}

async function submitSegment(segPath, { apiKey, baseUrl, model, fetchFn = fetch }) {
  const raw = fs.readFileSync(segPath);
  const payload = {
    model: model || DEFAULT_MODEL,
    input: { file_urls: [`data:audio/mp4;base64,${raw.toString('base64')}`] },
    parameters: {},
  };
  const body = await fetchJson(
    `${normalizeBase(baseUrl)}/api/v1/services/audio/asr/transcription`,
    {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
        'X-DashScope-Async': 'enable',
      },
      body: JSON.stringify(payload),
    },
    SUBMIT_TIMEOUT_MS,
    fetchFn
  );
  const taskId = body && body.output && body.output.task_id;
  if (!taskId) throw new Error(`DashScope 提交未返回 task_id：${JSON.stringify(body).slice(0, 300)}`);
  return taskId;
}

async function waitTask(taskId, { apiKey, baseUrl, fetchFn = fetch, pollMs = POLL_INTERVAL_MS, maxWaitMs = TASK_MAX_WAIT_MS }) {
  const deadline = Date.now() + maxWaitMs;
  const base = normalizeBase(baseUrl);
  while (Date.now() < deadline) {
    const body = await fetchJson(
      `${base}/api/v1/tasks/${taskId}`,
      { headers: { Authorization: `Bearer ${apiKey}` } },
      60000,
      fetchFn
    );
    const output = (body && body.output) || {};
    const status = output.task_status;
    if (status === 'SUCCEEDED') {
      const results = Array.isArray(output.results) ? output.results : [];
      const url = results[0] && results[0].transcription_url;
      if (!url) throw new Error('DashScope 任务成功但缺少 transcription_url');
      const doc = await fetchJson(url, {}, 120000, fetchFn);
      const transcripts = Array.isArray(doc.transcripts) ? doc.transcripts : [];
      return transcripts.map((t) => String((t && t.text) || '')).join('').trim();
    }
    if (status === 'FAILED') {
      throw new Error(`DashScope 转写任务失败：${JSON.stringify(output).slice(0, 300)}`);
    }
    await sleep(pollMs);
  }
  throw new Error('DashScope 转写任务轮询超时');
}

async function transcribeSegmentWithRetry(segPath, opts) {
  let lastErr;
  const maxRetry = opts.maxRetry == null ? MAX_RETRY : opts.maxRetry;
  for (let attempt = 0; attempt <= maxRetry; attempt++) {
    try {
      const taskId = await submitSegment(segPath, opts);
      return await waitTask(taskId, opts);
    } catch (e) {
      lastErr = e;
      log.warn(`DashScope 分片转写失败（第 ${attempt + 1} 次）：${String(e.message || e).slice(0, 160)}`);
      if (attempt < maxRetry) await sleep((attempt + 1) * 1500);
    }
  }
  throw lastErr;
}

async function transcribeDashScope(audioPath, opts = {}) {
  const apiKey = String(opts.apiKey || '').trim();
  if (!apiKey) throw new Error('未配置 DashScope ASR_API_KEY');
  const baseUrl = normalizeBase(opts.baseUrl || DEFAULT_BASE);
  const model = normalizeModel(opts.model);
  const onProgress = typeof opts.onProgress === 'function' ? opts.onProgress : null;

  const work = tmp.mkTmpDir('dashscope-asr');
  try {
    const segments = opts.segments || (await splitForDashScope(audioPath, work, opts));
    if (onProgress) {
      try {
        onProgress(0, segments.length);
      } catch {
        // ignore
      }
    }
    const texts = [];
    for (let i = 0; i < segments.length; i++) {
      log.info(`DashScope 转写第 ${i + 1}/${segments.length} 片（model=${model}）`);
      const text = await transcribeSegmentWithRetry(segments[i], { ...opts, apiKey, baseUrl, model });
      if (text) texts.push(text);
      if (onProgress) {
        try {
          onProgress(i + 1, segments.length);
        } catch {
          // ignore
        }
      }
    }
    const joined = texts.join('').trim();
    if (!joined) {
      return { ok: false, text: '', chunks: segments.length, error: 'DashScope 转写结果为空（视频可能没有语音轨）' };
    }
    return { ok: true, text: joined, chunks: segments.length, error: '' };
  } catch (e) {
    return { ok: false, text: '', chunks: 1, error: String(e.message || e) };
  } finally {
    tmp.cleanDir(work);
  }
}

module.exports = {
  DEFAULT_BASE,
  DEFAULT_MODEL,
  normalizeModel,
  isDashScopeConfig,
  normalizeBase,
  splitForDashScope,
  transcribeDashScope,
};
