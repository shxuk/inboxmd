

const fs = require('fs');
const path = require('path');

const asr = require('../../shared/asr'); 
const { run } = require('../../shared/run');
const log = require('../../shared/log');

const FFMPEG = process.env.FFMPEG_BIN || 'ffmpeg';

function frameTimes(duration, count) {
  const d = Number(duration);
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (!(d > 0) || n <= 0) return [];
  const out = [];
  for (let i = 0; i < n; i++) out.push(Math.round(((d * (i + 1)) / (n + 1)) * 1000) / 1000);
  return out;
}

async function extractFrames(mediaPath, outDir, opts = {}) {
  const count = Math.max(1, Math.floor(Number(opts.count) || 4));

  fs.mkdirSync(outDir, { recursive: true });

  const duration = await asr.durationSec(mediaPath);

  const times = frameTimes(duration, count);
  if (!times.length) {
    log.warn('抽帧跳过：量不出视频时长');
    return [];
  }

  const frames = [];
  for (let i = 0; i < times.length; i++) {
    const out = path.join(outDir, `frame-${String(i + 1).padStart(2, '0')}.jpg`);
    try {
      await run(
        FFMPEG,

        ['-y', '-ss', String(times[i]), '-i', mediaPath, '-frames:v', '1', '-update', '1', '-q:v', '3', out],
        { timeout: 60000 }
      );
      frames.push(out);
    } catch (e) {
      log.warn(`第 ${i + 1} 帧抽取失败（跳过）：${String(e.message || e).slice(0, 120)}`);
    }
  }
  return frames;
}

module.exports = { frameTimes, extractFrames };
