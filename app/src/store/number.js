const fs = require('fs');
const path = require('path');

const configModule = require('../config');
const { settings } = configModule;

const PREFIX_RE = /【(\d+)】/;

let high = 0;
const index = new Map();

function pad3(n) {
  return String(n).padStart(3, '0');
}

function codeFor(n) {
  return pad3(n);
}

function parse(code) {
  const m = String(code == null ? '' : code).match(/^(\d{1,4})$/);
  if (!m) return null;
  const n = Number(m[1]);
  if (!Number.isSafeInteger(n) || n < 1) return null;
  return n;
}

function codeIn(name) {
  const m = String(name || '').match(PREFIX_RE);
  if (!m) return '';
  const n = Number(m[1]);
  if (!Number.isSafeInteger(n) || n < 1) return '';
  return pad3(n);
}

function listFiles(dir) {
  const out = [];
  let items;
  try {
    items = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const d of items) {
    const p = path.join(dir, d.name);
    if (d.isDirectory()) out.push(...listFiles(p));
    else out.push(p);
  }
  return out;
}

function scan() {
  index.clear();
  let max = 0;
  let count = 0;
  for (const p of listFiles(settings.inboxDir)) {
    if (!p.toLowerCase().endsWith('.md')) continue;
    const code = codeIn(path.basename(p));
    if (!code) continue;
    index.set(code, p);
    count++;
    const n = Number(code);
    if (n > max) max = n;
  }
  if (max > high) high = max;
  return { count, max: high ? codeFor(high) : '' };
}

function init() {
  return scan();
}

function allocate() {
  high += 1;
  return codeFor(high);
}

function register(code, file) {
  if (!code || !file) return;
  index.set(pad3(Number(code)), file);
}

module.exports = { codeFor, parse, codeIn, init, allocate, register };
