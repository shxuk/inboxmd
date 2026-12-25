const note = require('../store/note');
const store = require('../store/disk');
const number = require('../store/number');

function titleFrom(parsed) {
  const raw = (parsed.title || parsed.text.split('\n')[0] || '').replace(/\*\*/g, '').trim();
  return raw.slice(0, 30) || '速记';
}

function savePostText(parsed) {
  if (!parsed || !parsed.text || !parsed.text.trim()) return null;
  const title = titleFrom(parsed);
  const code = number.allocate();
  const display = note.displayTitle(code, title);
  const md = note.buildNote({ type: '速记', title, body: parsed.text, origin: '文字', number: code });
  const file = store.saveText('', note.fileName(display), md);
  number.register(code, file);
  return { title: display, file, receipt: `收到文字【${code}】已存盘。` };
}

module.exports = { savePostText };
