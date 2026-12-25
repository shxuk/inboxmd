

const fs = require('fs');
const path = require('path');

const LOG_DIR = process.env.LOG_DIR || path.join(__dirname, '..', '..', 'logs');
const OK_DIR = path.join(LOG_DIR, 'ok');
const ERR_DIR = path.join(LOG_DIR, 'err');
const RETAIN_DAYS = Math.max(1, Number(process.env.LOG_RETAIN_DAYS || 7));

function ensureDirs() {
  try {
    fs.mkdirSync(OK_DIR, { recursive: true });
    fs.mkdirSync(ERR_DIR, { recursive: true });
  } catch {

  }
}
ensureDirs();

const day = () => new Date().toISOString().slice(0, 10);

function write(tag, msg, err) {
  const text = err ? `${msg} :: ${err.message || err}` : msg;
  const line = `[${new Date().toISOString()}] [${tag}] ${text}`;
  console.log(line);
  try {
    const file = path.join(tag === 'ERR' ? ERR_DIR : LOG_DIR, `${day()}.log`);
    fs.appendFileSync(file, line + '\n');
  } catch {

  }
}

function mark(name, content = '') {
  ensureDirs();
  try {
    fs.writeFileSync(path.join(OK_DIR, name), `[${new Date().toISOString()}] ${content}\n`);
    return true;
  } catch {
    return false;
  }
}

function cleanup(now = Date.now()) {
  const maxAge = RETAIN_DAYS * 24 * 60 * 60 * 1000;
  let removed = 0;
  for (const dir of [LOG_DIR, ERR_DIR]) {
    let names = [];
    try {
      names = fs.readdirSync(dir).filter((f) => f.endsWith('.log'));
    } catch {
      continue;
    }
    for (const f of names) {
      const p = path.join(dir, f);
      try {
        if (now - fs.statSync(p).mtimeMs > maxAge) {
          fs.unlinkSync(p);
          removed++;
        }
      } catch {

      }
    }
  }
  return removed;
}

module.exports = {
  info: (msg) => write('INFO', msg),
  warn: (msg) => write('WARN', msg),
  err: (msg, e) => write('ERR', msg, e),
  mark,
  cleanup,
  RETAIN_DAYS,
};
