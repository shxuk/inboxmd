

const fs = require('fs');
const path = require('path');

const configModule = require('../config');
const { settings } = configModule;
const log = require('../shared/log');

const SEEN_MAX = 20000;
const seen = new Set();

function alreadyHandled(messageId) {
  if (!messageId) return false;
  if (seen.has(messageId)) return true;
  seen.add(messageId);

  if (seen.size > SEEN_MAX) {
    for (const v of seen) {
      seen.delete(v);
      if (seen.size <= SEEN_MAX) break;
    }
  }
  return false;
}

function forget(messageId) {
  if (messageId) seen.delete(messageId);
}

function uniquePath(dir, fileName, exists = fs.existsSync) {
  let file = path.join(dir, fileName);
  if (!exists(file)) return file;
  const ext = path.extname(fileName);
  const base = fileName.slice(0, fileName.length - ext.length);
  let seq = 1;
  do {
    seq++;
    file = path.join(dir, `${base}_${seq}${ext}`);
  } while (exists(file));
  return file;
}

function uniqueSubdir(parentDir, name) {
  fs.mkdirSync(parentDir, { recursive: true });
  let dir = path.join(parentDir, name);
  if (!fs.existsSync(dir)) {
    fs.mkdirSync(dir, { recursive: true });
    return name;
  }
  let seq = 1;
  do {
    seq++;
    dir = path.join(parentDir, `${name}_${seq}`);
  } while (fs.existsSync(dir));
  fs.mkdirSync(dir, { recursive: true });
  return `${name}_${seq}`;
}

function saveText(subDir, fileName, content) {
  const dir = subDir ? path.join(settings.inboxDir, subDir) : settings.inboxDir;
  fs.mkdirSync(dir, { recursive: true });
  const file = uniquePath(dir, fileName);
  fs.writeFileSync(file, content, 'utf8');
  log.info(`已落盘：${file}`);
  return file;
}

function saveBinary(subDir, fileName, buffer) {
  const dir = subDir ? path.join(settings.inboxDir, subDir) : settings.inboxDir;
  fs.mkdirSync(dir, { recursive: true });
  const file = uniquePath(dir, fileName);
  fs.writeFileSync(file, buffer);
  log.info(`已落盘：${file}`);
  return file;
}

function reachable() {
  try {
    fs.mkdirSync(settings.inboxDir, { recursive: true });
    fs.accessSync(settings.inboxDir, fs.constants.W_OK);
    return true;
  } catch {
    return false;
  }
}

function todayCount() {
  try {
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    const walk = (dir) =>
      fs.readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
        const p = path.join(dir, d.name);
        return d.isDirectory() ? walk(p) : [p];
      });
    return walk(settings.inboxDir).filter((f) => {
      try {
        return fs.statSync(f).mtime >= start;
      } catch {
        return false;
      }
    }).length;
  } catch {
    return 0;
  }
}

module.exports = { alreadyHandled, forget, uniquePath, uniqueSubdir, saveText, saveBinary, reachable, todayCount };
