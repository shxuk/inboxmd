const configModule = require('../config');

const DEFAULT_MAX_CHARS = 200;
const MAX_PARA_SENTENCES = 5;

function splitSentences(line) {
  const s = String(line || '').trim();
  if (!s) return [];
  return (s.match(/[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+/g) || [])
    .map((x) => x.trim())
    .filter(Boolean);
}

function fallbackParagraphs(text, opts = {}) {
  const maxChars = opts.maxChars || DEFAULT_MAX_CHARS;
  const maxSentences = opts.maxSentences || MAX_PARA_SENTENCES;
  const paras = [];
  for (const rawLine of String(text || '').split(/\n+/)) {
    let cur = '';
    let count = 0;
    for (const s of splitSentences(rawLine)) {
      if (cur && (cur.length + s.length > maxChars || count >= maxSentences)) {
        paras.push(cur);
        cur = s;
        count = 1;
      } else {
        cur += s;
        count += 1;
      }
    }
    if (cur) paras.push(cur);
  }
  return paras.join('\n\n');
}

function transcriptBody(text) {
  const raw = String(text == null ? '' : text).trim();
  if (!raw) return '';
  if (configModule.config.format_enabled === false) return raw;
  return fallbackParagraphs(raw);
}

module.exports = { transcriptBody, fallbackParagraphs };
