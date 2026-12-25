

const fs = require('fs');
const os = require('os');
const path = require('path');

const configModule = require('../config');
const log = require('./log');

const PREFIX = 'inboxmd-';

function mkTmpDir(tag) {
  return fs.mkdtempSync(path.join(os.tmpdir(), `${PREFIX}${tag}-`));
}

function cleanDir(dir) {
  if (!dir) return false;
  try {
    fs.rmSync(dir, { recursive: true, force: true });
    return true;
  } catch (e) {
    log.warn(`临时目录没删掉（下次启动会再扫一遍）：${dir} :: ${e.message || e}`);
    return false;
  }
}

function sweepStale(dir = os.tmpdir()) {
  const out = { dirs: 0, files: 0, bytes: 0 };

  let inbox = '';
  try {
    inbox = path.resolve(configModule.settings.inboxDir);
  } catch {
    inbox = '';
  }
  let names = [];
  try {
    names = fs.readdirSync(dir).filter((n) => n.startsWith(PREFIX));
  } catch {
    return out; 
  }
  for (const n of names) {
    const p = path.join(dir, n);
    if (inbox && path.resolve(p) === inbox) continue;
    try {
      const st = fs.statSync(p);
      if (st.isDirectory()) {
        out.bytes += dirSize(p);
        fs.rmSync(p, { recursive: true, force: true });
        out.dirs++;
      } else {
        out.bytes += st.size;
        fs.unlinkSync(p);
        out.files++;
      }
    } catch {

    }
  }
  return out;
}

function dirSize(root) {
  let total = 0;
  const walk = (d) => {
    let items = [];
    try {
      items = fs.readdirSync(d, { withFileTypes: true });
    } catch {
      return;
    }
    for (const it of items) {
      try {
        if (it.isDirectory()) walk(path.join(d, it.name));
        else total += fs.statSync(path.join(d, it.name)).size;
      } catch {

      }
    }
  };
  walk(root);
  return total;
}

module.exports = { mkTmpDir, cleanDir, sweepStale };
