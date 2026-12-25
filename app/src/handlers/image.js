const fs = require('fs');
const path = require('path');

const configModule = require('../config');
const feishu = require('../ports/feishu');
const { chatWithImage } = require('../shared/llm');
const { enrich } = require('../shared/polish');
const { imageExt } = require('../ports/content');
const note = require('../store/note');
const store = require('../store/disk');
const number = require('../store/number');
const tmp = require('../shared/tmp');
const log = require('../shared/log');

const OCR_PROMPT = `请做两件事，只输出 Markdown，不要解释：
1. 把图片里的文字原样抄下来（没有文字就跳过这一步）；
2. 用一两句话说明这张图在讲什么。`;

async function saveImageNote({ messageId, imageKey, download = feishu.downloadResource }) {
  const work = tmp.mkTmpDir('img');
  try {
    const dest = path.join(work, 'raw.bin');
    let buf;
    let contentType = '';
    try {
      const r = await download({ messageId, fileKey: imageKey, kind: 'image', destPath: dest });
      contentType = (r && r.contentType) || '';
      buf = fs.readFileSync(dest);
    } catch (e) {
      log.err('图片下载失败', e);
      return { ok: false, retryable: true, receipt: '图片没下下来，这条先跳过' };
    }

    const code = number.allocate();

    let ocrText = '';
    if (configModule.config.ocr_enabled) {
      try {
        ocrText = await chatWithImage(OCR_PROMPT, dest);
      } catch (e) {
        log.err('图片识别失败', e);
      }
    }

    const meta = ocrText ? await enrich(ocrText) : { title: '', summary: '', points: [], flow: [] };
    const title = meta.title || '图片';

    let imgFile = '';
    try {
      imgFile = store.saveBinary('附件', `${note.displayTitle(code, title)}.${imageExt(buf, contentType)}`, buf);
    } catch (e) {
      log.err('原图落盘失败（后面只整理提取到的文字）', e);
    }

    const body = [imgFile ? `![[${path.basename(imgFile)}]]` : '', ocrText].filter(Boolean).join('\n\n');
    const md = note.buildNote({
      type: '图片',
      title,
      summary: meta.summary,
      points: meta.points,
      flow: meta.flow,
      body,
      origin: '图片',
      imageFile: imgFile ? path.basename(imgFile) : '',
      number: code,
    });
    const file = store.saveText('', note.fileName(note.displayTitle(code, title)), md);
    number.register(code, file);

    return {
      ok: true,
      title: note.displayTitle(code, title),
      file,
      receipt: `收到图片【${code}】已存盘。`,
    };
  } finally {
    tmp.cleanDir(work);
  }
}

module.exports = { saveImageNote };
