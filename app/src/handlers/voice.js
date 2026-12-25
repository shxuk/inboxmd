const path = require('path');

const configModule = require('../config');
const feishu = require('../ports/feishu');
const asr = require('../shared/asr');
const { enrich, formatTranscript } = require('../shared/polish');
const note = require('../store/note');
const store = require('../store/disk');
const number = require('../store/number');
const log = require('../shared/log');

async function handleVoice({ messageId, parsed, work, say, onCode }) {
  if (!configModule.config.asr_enabled) {
    return { ok: false, receipt: '语音转写当前是关的（设置里打开 asr 就行）' };
  }
  if (!(await asr.hasFfmpeg())) {
    return { ok: false, receipt: '容器里没有 ffmpeg，语音暂时处理不了' };
  }

  const raw = path.join(work, 'voice.bin');
  try {
    await feishu.downloadResource({ messageId, fileKey: parsed.fileKey, kind: 'file', destPath: raw });
  } catch (e) {
    log.err('语音下载失败', e);
    return { ok: false, retryable: true, receipt: '语音没下下来，这条先跳过' };
  }

  const code = number.allocate();
  if (typeof onCode === 'function') await onCode(code);

  say({ stage: 'extracting' });
  let wav;
  try {
    wav = await asr.toWav(raw, work);
  } catch (e) {
    log.err('语音转 wav 失败', e);
    return { ok: false, receipt: '音频提取失败，这条先跳过' };
  }

  say({ stage: 'transcribing', done: 0, total: 0 });
  const tr = await asr.transcribeAuto(wav, {
    onProgress: (done, total) => say({ stage: 'transcribing', done, total }),
  });
  if (!tr.ok) {
    return { ok: false, retryable: true, receipt: `转写没完成（${tr.error}），不保存半截笔记` };
  }

  say({ stage: 'organizing' });
  const body = await formatTranscript(tr.text);

  const meta = await enrich(tr.text);
  const title = meta.title || '语音';
  const display = note.displayTitle(code, title);
  const md = note.buildNote({
    type: '语音',
    title,
    summary: meta.summary,
    points: meta.points,
    flow: meta.flow,
    body,
    origin: '语音',
    number: code,
  });
  const file = store.saveText('', note.fileName(display), md);
  number.register(code, file);
  return {
    ok: true,
    title: display,
    file,
    brief: {
      title: display,
      summary: meta.summary,
      points: meta.points,
      file: path.relative(configModule.settings.inboxDir, file),
    },
  };
}

module.exports = { handleVoice };
