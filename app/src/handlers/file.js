

const fs = require('fs');
const path = require('path');

const feishu = require('../ports/feishu');
const store = require('../store/disk');
const note = require('../store/note');
const number = require('../store/number');
const log = require('../shared/log');

async function handleFile({ messageId, parsed, work }) {
  const raw = note.safeName(parsed.fileName || 'attachment.bin', 'attachment.bin');
  const suffix = path.extname(raw);
  const base = suffix ? raw.slice(0, raw.length - suffix.length) : raw;
  const dest = path.join(work, raw);
  try {
    await feishu.downloadResource({ messageId, fileKey: parsed.fileKey, kind: 'file', destPath: dest });
    const code = number.allocate();
    const display = note.displayTitle(code, base);
    store.saveBinary('附件', `${display}${suffix}`, fs.readFileSync(dest));
    return { ok: true, title: display, receipt: `收到文件【${code}】已存盘。` };
  } catch (e) {
    log.err('文件下载失败', e);
    return { ok: false, retryable: true, receipt: '文件没下下来，这条先跳过' };
  }
}

module.exports = { handleFile };
