const fs = require('fs');
const path = require('path');

const { run } = require('./run');
const { transcribe, asrProvider } = require('./llm');
const { transcribeDashScope } = require('./dashscope_asr');
const tmp = require('./tmp');
const log = require('./log');

const FFMPEG = process.env.FFMPEG_BIN || 'ffmpeg';
const ASR_HARD_LIMIT_SEC = 30;
const rawChunkSec = Number(process.env.ASR_CHUNK_SEC || 25);

// OpenAI 兼容短音频接口的兜底片长。真正切片秒数由 config.json 的 asr.chunk_sec 决定：
// 0 表示整文件直发（适合 DashScope filetrans 或带内部切片的网关）。
const CHUNK_SEC = Math.min(ASR_HARD_LIMIT_SEC, rawChunkSec > 0 ? rawChunkSec : 25);

function chunkSec() {
  const cfg = (require('../config').config || {}).asr || {};
  const raw = cfg.chunk_sec == null || cfg.chunk_sec === '' ? CHUNK_SEC : Number(cfg.chunk_sec);
  return raw > 0 ? raw : 0;
}
const CONCURRENCY = Math.max(1, Number(process.env.ASR_CONCURRENCY || 2));
const RETRIES = Math.max(0, Number(process.env.ASR_RETRIES || 5));
const RETRY_DELAY_MS = Math.max(0, Number(process.env.ASR_RETRY_DELAY_MS || 2000));
const RETRY_DELAY_CAP_MS = 60000;
const MIN_CHUNK_SEC = 5;
const FFMPEG_TIMEOUT = 180000;

const NOISE_LADDER = ['-35dB', '-30dB', '-25dB', '-20dB'];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function hasFfmpeg() {
  try {
    await run(FFMPEG, ['-version'], { timeout: 20000 });
    return true;
  } catch {
    return false;
  }
}

async function toWav(inputPath, outDir) {
  const dir = outDir || tmp.mkTmpDir('wav');
  const out = path.join(dir, 'audio.wav');
  await run(
    FFMPEG,
    ['-y', '-i', inputPath, '-vn', '-ac', '1', '-ar', '16000', '-f', 'wav', out],
    { timeout: FFMPEG_TIMEOUT }
  );
  return out;
}

async function durationSec(file) {
  const pick = (text) => {
    const m = String(text).match(/Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)/);
    return m ? Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]) : 0;
  };
  try {
    const { stdout, stderr } = await run(FFMPEG, ['-i', file], { timeout: 30000 });
    return pick(stdout + stderr);
  } catch (e) {
    return pick(String(e.stderr || '') + String(e.stdout || ''));
  }
}

function parseSilenceLog(out) {
  const silences = [];
  let cur = null;
  const re = /silence_(start|end):\s*(-?\d+\.?\d*)/g;
  let m;
  while ((m = re.exec(String(out || ''))) !== null) {
    if (m[1] === 'start') cur = { start: parseFloat(m[2]), end: null };
    else if (cur) {
      cur.end = parseFloat(m[2]);
      silences.push(cur);
      cur = null;
    }
  }
  return silences;
}

async function detectSilences(wavPath, opts = {}) {
  const minDur = opts.minDur || 0.35;
  const ladder = opts.noiseDb ? [opts.noiseDb] : NOISE_LADDER;
  const need = Math.max(1, opts.minSegments || 1);
  let best = [];
  for (const noise of ladder) {
    const { stdout, stderr } = await run(
      FFMPEG,
      ['-i', wavPath, '-af', `silencedetect=noise=${noise}:d=${minDur}`, '-f', 'null', '-'],
      { timeout: FFMPEG_TIMEOUT }
    );
    const sil = parseSilenceLog(stdout + stderr);
    if (sil.length > best.length) best = sil;
    if (best.length >= need) break;
  }
  return best;
}

function planChunks(duration, silences, opts = {}) {
  const maxSec = opts.maxSec || CHUNK_SEC;
  const minSec = opts.minSec || MIN_CHUNK_SEC;
  const round3 = (n) => Math.round(n * 1000) / 1000;

  if (!(duration > 0)) return [];
  if (duration <= maxSec) return [{ index: 0, start: 0, dur: round3(duration) }];

  const sil = (silences || []).slice().sort((a, b) => a.start - b.start);
  const chunks = [];
  let cursor = 0;
  let guard = 0;

  while (cursor < duration - 0.05 && guard++ < 10000) {
    const remain = duration - cursor;
    if (remain <= maxSec) {
      chunks.push({ index: chunks.length, start: round3(cursor), dur: round3(remain) });
      break;
    }
    const limit = cursor + maxSec;

    let cut = null;
    for (const s of sil) {
      if (s.start >= limit) break;
      const end = s.end == null || s.end > limit ? limit : s.end;
      const mid = (s.start + end) / 2;
      if (mid > cursor + minSec && mid <= limit) cut = mid;
    }
    if (cut == null) cut = limit;
    chunks.push({ index: chunks.length, start: round3(cursor), dur: round3(cut - cursor) });
    cursor = cut;
  }
  return chunks;
}

async function sliceWav(wavPath, start, dur, outPath) {
  await run(
    FFMPEG,
    ['-y', '-ss', String(start), '-t', String(dur), '-i', wavPath, '-ar', '16000', '-ac', '1', '-f', 'wav', outPath],
    { timeout: 60000 }
  );
  if (!fs.existsSync(outPath)) throw new Error('切片没产出文件');
  return outPath;
}

async function retryAsrCall(asrFn, retries = RETRIES, delayMs = RETRY_DELAY_MS, sleepFn = sleep) {
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      const t = await asrFn();
      if (t) return t;
    } catch (e) {
      log.warn(`转写第 ${attempt + 1} 次尝试失败：${String(e.message || e).slice(0, 140)}`);
    }
    if (attempt < retries) {
      const wait = Math.min(delayMs * 2 ** attempt, RETRY_DELAY_CAP_MS);
      log.warn(`退避 ${Math.round(wait / 1000)} 秒后重试`);
      await sleepFn(wait);
    }
  }
  return '';
}

function joinTranscripts(parts) {
  let out = '';
  for (const raw of (parts || []).map((s) => String(s == null ? '' : s).trim()).filter(Boolean)) {
    if (!out) {
      out = raw;
      continue;
    }
    let next = raw;
    const lead = next.match(/^[，。！？；：、,.!?;:…]+/);
    if (lead && /[，。！？；：、,.!?;:…]$/.test(out)) next = next.slice(lead[0].length);
    if (next) out += next;
  }
  return out
    .replace(/[ \t]+([，。！？、；：”』】）])/g, '$1')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{2,}/g, '\n')
    .trim();
}

async function transcribeLong(wavPath, opts = {}) {
  // 若未注入测试桩且配置为阿里云 DashScope（qwen-audio-3.1-asr-flash-filetrans），直连原生异步接口，无需额外垫片
  if (!opts.asrFn) {
    const p = asrProvider();
    if (p.provider === 'dashscope') {
      return transcribeDashScope(wavPath, {
        apiKey: p.apiKey,
        baseUrl: p.baseUrl,
        model: p.model,
        onProgress: opts.onProgress,
      });
    }
  }

  const asrFn = opts.asrFn || transcribe;
  const concurrency = Math.max(1, opts.concurrency || CONCURRENCY);
  const retries = Math.max(0, opts.retries == null ? RETRIES : opts.retries);
  const retryDelayMs = Math.max(0, opts.retryDelayMs == null ? RETRY_DELAY_MS : opts.retryDelayMs);
  const duration = await durationSec(wavPath);
  const maxSec = chunkSec();

  const onProgress = typeof opts.onProgress === 'function' ? opts.onProgress : null;
  const report = (done, total) => {
    if (!onProgress) return;
    try {
      onProgress(done, total);
    } catch {
      // ignore
    }
  };

  if (!(duration > 0) || maxSec <= 0 || duration <= maxSec) {
    if (!(duration > 0)) log.warn('量不出音频时长，整段送一次');
    if (maxSec <= 0) log.info(`整文件直发转写（时长约 ${Math.round(duration)} 秒，不切片）`);
    report(0, 1);
    const t = await retryAsrCall(() => asrFn(wavPath), retries, retryDelayMs);
    if (t) return { ok: true, text: t, chunks: 1, error: '' };
    return { ok: false, text: '', chunks: 1, error: '整段转写失败（重试后仍无结果）' };
  }

  const need = Math.ceil(duration / maxSec) + 2;
  let silences = [];
  try {
    silences = await detectSilences(wavPath, { minSegments: need });
  } catch (e) {
    log.warn(`静音检测失败，退回等长切：${String(e.message || e).slice(0, 140)}`);
  }

  const plan = planChunks(duration, silences, { maxSec });
  if (!plan.length) {
    return { ok: false, text: '', chunks: 0, error: '切分计划为空（音频时长异常）' };
  }

  log.info(
    `转写：时长约 ${Math.round(duration)} 秒，切成 ${plan.length} 片` +
      `（每片 ≤${maxSec} 秒，静音点 ${silences.length} 个，并发 ${concurrency}，失败重试 ${retries} 次）`
  );

  const dir = path.dirname(wavPath);
  report(0, plan.length);
  const results = new Array(plan.length).fill('');
  let failed = 0;
  let done = 0;
  let next = 0;

  async function worker() {
    while (true) {
      const i = next++;
      if (i >= plan.length) return;
      const c = plan[i];
      const part = path.join(dir, `part-${String(i).padStart(3, '0')}.wav`);
      let text = '';
      try {
        await sliceWav(wavPath, c.start, c.dur, part);
        text = await retryAsrCall(() => asrFn(part), retries, retryDelayMs);
      } catch (e) {
        log.err(`第 ${i + 1} 片处理失败`, e);
        text = '';
      }
      try {
        fs.unlinkSync(part);
      } catch {
        // ignore
      }
      if (text) results[i] = text;
      else {
        failed++;
        log.err(`${i + 1}/${plan.length} 片转写失败（重试 ${retries} 次后仍无结果）`);
      }
      log.info(`转写进度：${++done}/${plan.length}`);
      report(done, plan.length);
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, plan.length) }, worker));

  if (failed) {
    return { ok: false, text: '', chunks: plan.length, error: `有 ${failed} 片失败（共 ${plan.length} 片）` };
  }

  const text = joinTranscripts(results);
  if (!text) {
    return { ok: false, text: '', chunks: plan.length, error: '转写结果为空（视频可能没有语音轨）' };
  }
  return { ok: true, text, chunks: plan.length, error: '' };
}

const LOCAL_TIMEOUT_MS = Math.max(60000, Number(process.env.LOCAL_ASR_TIMEOUT_MS || 600000));

function localUrl() {
  const cfg = require('../config').config;
  return String(cfg.asr_local_url || 'http://127.0.0.1:9100').replace(/\/+$/, '');
}

function asrMode() {
  const mode = String(require('../config').config.asr_mode || 'cloud').toLowerCase();
  return ['cloud', 'local', 'auto'].includes(mode) ? mode : 'cloud';
}

async function localHealthy() {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 1500);
    const res = await fetch(`${localUrl()}/health`, { signal: ctrl.signal });
    clearTimeout(timer);
    return res.ok;
  } catch {
    return false;
  }
}

async function transcribeLocal(audioPath) {
  const buf = fs.readFileSync(audioPath);
  const form = new FormData();
  form.append('file', new Blob([buf]), path.basename(audioPath));

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), LOCAL_TIMEOUT_MS);
  try {
    const res = await fetch(`${localUrl()}/transcribe`, {
      method: 'POST',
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

async function transcribeAuto(wavPath, opts = {}) {
  const mode = opts.mode || asrMode();
  const localFn = opts.localFn || transcribeLocal;

  if (mode === 'local') {
    if (opts.localFn ? false : !(await localHealthy())) {
      return { ok: false, text: '', chunks: 1, via: 'local', error: `本地转写服务不在（${localUrl()}），检查 asr-service 的容器是否在跑` };
    }
    report0(opts);
    const t = await retryAsrCall(() => localFn(wavPath), 2, 3000);
    if (t) return { ok: true, text: t, chunks: 1, via: 'local', error: '' };
    return { ok: false, text: '', chunks: 1, via: 'local', error: '本地转写失败（重试后仍无结果）' };
  }

  const r = await transcribeLong(wavPath, opts);
  if (r.ok) return { ...r, via: 'cloud' };

  if (mode === 'auto') {
    log.warn(`云转写失败（${r.error}），尝试本地兜底`);
    if (opts.localFn || (await localHealthy())) {
      const t = await retryAsrCall(() => localFn(wavPath), 2, 3000);
      if (t) return { ok: true, text: t, chunks: 1, via: 'local-fallback', error: '' };
      log.warn('本地兜底也失败了');
    } else {
      log.warn('本地转写服务不在，无法兜底');
    }
  }
  return { ...r, via: 'cloud' };
}

function report0(opts) {
  const cb = opts && opts.onProgress;
  if (typeof cb !== 'function') return;
  try {
    cb(0, 1);
  } catch {
    // ignore
  }
}

module.exports = {
  hasFfmpeg,
  toWav,
  durationSec,
  parseSilenceLog,
  planChunks,
  retryAsrCall,
  joinTranscripts,
  transcribeLong,
  transcribeAuto,
  localUrl,
  asrMode,
  CHUNK_SEC,
};
