const tmp = require('../shared/tmp');
const { parseContent } = require('../ports/content');
const { savePostText } = require('../handlers/text');
const { saveImageNote } = require('../handlers/image');
const { handleVoice } = require('../handlers/voice');
const { handleFile } = require('../handlers/file');

async function handleMessage(args) {
  const work = tmp.mkTmpDir('ingest');
  try {
    return await routeMessage({ ...args, work });
  } finally {
    tmp.cleanDir(work);
  }
}

async function routeMessage({ messageId, messageType, contentJson, onStage, onCode, work }) {
  const parsed = parseContent(messageType, contentJson);
  const say = typeof onStage === 'function' ? onStage : () => {};

  if (parsed.text && !parsed.imageKey && !parsed.fileKey) {
    const text = savePostText(parsed);
    return { ok: true, title: text.title, file: text.file, receipt: text.receipt };
  }

  if (parsed.kind === 'image') {
    return saveImageNote({ messageId, imageKey: parsed.imageKey });
  }

  if (parsed.kind === 'audio') {
    return handleVoice({ messageId, parsed, work, say, onCode });
  }

  if (parsed.kind === 'file') {
    return handleFile({ messageId, parsed, work });
  }

  return { ok: false, receipt: `这种消息（${messageType}）暂时还处理不了` };
}

module.exports = { handleMessage };
