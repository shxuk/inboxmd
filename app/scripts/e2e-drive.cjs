#!/usr/bin/env node

const path = require('path');
const fs = require('fs');
const { execFile } = require('child_process');

const ROOT = path.join(__dirname, '..');
const log = (m) => console.log(`[e2e] ${m}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sh = (cmd, args, timeout = 180000) =>
  new Promise((resolve, reject) => {
    execFile(cmd, args, { timeout, maxBuffer: 32 * 1024 * 1024 }, (err, stdout, stderr) =>
      err ? reject(Object.assign(err, { stderr: String(stderr).slice(-400) })) : resolve(String(stdout))
    );
  });

const configModule = require('../src/config');
const { settings } = configModule;
const feishu = require('../src/ports/feishu');

const receipts = [];
let currentCase = '';
function teeFeishu(live) {
  for (const name of ['replyText', 'replyCard']) {
    const orig = feishu[name];
    feishu[name] = async (...args) => {
      const arg = args[1];
      const text = typeof arg === 'string' ? arg : JSON.stringify(arg);
      receipts.push({ case: currentCase, name, text: String(text).slice(0, 2000) });
      if (!live) return true;
      return orig.apply(feishu, args);
    };
  }
}

async function findChatId() {
  try {
    const token = await feishu.tenantToken();
    const res = await fetch('https://open.feishu.cn/open-apis/im/v1/chats?page_size=50', {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(15000),
    });
    const data = await res.json();
    const items = (data && data.data && data.data.items) || [];
    const p2p = items.find((c) => c.chat_type === 'p2p' || c.chat_mode === 'p2p');
    return p2p ? p2p.chat_id : (items[0] && items[0].chat_id) || '';
  } catch (e) {
    log(`会话探测失败（${String(e.message || e).slice(0, 120)}）→ 回执改捕获模式`);
    return '';
  }
}

function mkEvent(text) {
  const mid = `om-e2e-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  return {
    event_id: `ev-${mid}`,
    sender: {},
    message: {
      message_id: mid,
      message_type: 'text',
      chat_type: 'group', 
      chat_id: CHAT_ID || 'oc_e2e_capture',
      content: JSON.stringify({ text }),
    },
  };
}

const results = [];
async function run(name, fn) {
  currentCase = name;
  const t0 = Date.now();
  try {
    await fn();
    results.push({ name, ok: true, ms: Date.now() - t0 });
    log(`PASS ${name}（${((Date.now() - t0) / 1000).toFixed(1)}s）`);
  } catch (e) {
    results.push({ name, ok: false, ms: Date.now() - t0, err: String((e && e.message) || e) });
    log(`FAIL ${name}：${String((e && e.message) || e).slice(0, 300)}`);
  }
  currentCase = '';
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}
async function waitUntil(fn, timeoutMs, everyMs = 500) {
  const end = Date.now() + timeoutMs;
  for (;;) {
    const v = await fn();
    if (v) return v;
    if (Date.now() > end) return null;
    await sleep(everyMs);
  }
}
const caseReceipts = (c) => receipts.filter((r) => r.case === c);
const waitReceipt = (c, substr, timeoutMs) =>
  waitUntil(() => caseReceipts(c).find((r) => r.text.includes(substr)) || null, timeoutMs);
const inboxMd = () =>
  (function walk(dir) {
    let out = [];
    for (const f of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, f.name);
      if (f.isDirectory()) out = out.concat(walk(p));
      else if (f.name.endsWith('.md')) out.push(p);
    }
    return out;
  })(settings.inboxDir);
const readSafe = (p) => {
  try {
    return fs.readFileSync(p, 'utf8');
  } catch {
    return '';
  }
};

const { onMessage } = require('../src/index');
const { handleVideo } = require('../src/handlers/video');

let CHAT_ID = '';

async function caseDouyin() {
  await onMessage(mkEvent('https://v.douyin.com/SUGB-p2JBq4/'));
  const outcome = await waitUntil(() => {
    const rs = caseReceipts('C4 抖音真链接');
    if (rs.find((r) => r.name === 'replyCard')) return { ok: true };
    if (rs.find((r) => /cookie|失效|故障|失败/.test(r.text))) return { ok: false };
    return null;
  }, 360000);
  assert(outcome, '6 分钟内既没转成也没走失败分支');
  log(outcome.ok ? '  抖音真链接下载转写成功（真机全链路）' : '  抖音没转成（无 cookie 属预期），收到失败回执');
}

async function caseHandleVideo(mode) {
  const dir = path.join(ROOT, 'e2e', 'tmp');
  fs.mkdirSync(dir, { recursive: true });
  const mp4 = path.join(dir, 'e2e-sample.mp4');
  if (!fs.existsSync(mp4)) {
    await sh('ffmpeg', [
      '-y', '-f', 'lavfi', '-i', 'testsrc=duration=60:size=320x240:rate=15',
      '-f', 'lavfi', '-i', 'sine=frequency=440:duration=60',
      '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', mp4,
    ]);
  }
  configModule.config.asr_mode = mode; 

  const platform = { key: 'douyin', name: '抖音', saveDir: '抖音转写' };
  const url = 'https://www.douyin.com/video/e2e-sample';
  const fetcher = async () => ({ file: mp4, title: 'E2E 直链样片', channel: 'e2e', desc: '' });
  const mdir = path.join(settings.inboxDir, '🎞️媒体库');
  const dirsBefore = fs.existsSync(mdir)
    ? fs.readdirSync(mdir).filter((n) => fs.statSync(path.join(mdir, n)).isDirectory())
    : [];
  const t0 = Date.now();
  const result = await handleVideo({ url, platform, onStage: () => {}, fetcher });
  const secs = ((Date.now() - t0) / 1000).toFixed(1);
  assert(result.ok, `handleVideo 失败：${JSON.stringify(result).slice(0, 260)}`);
  log(`  asr_mode=${mode} → via=${result.via}，全链路 ${secs}s`);
  assert(result.via === (mode === 'local' ? 'local' : 'local-fallback'), `via=${result.via} 不符合 ${mode} 模式预期`);

  const dirsAfter = fs.readdirSync(mdir).filter((n) => fs.statSync(path.join(mdir, n)).isDirectory());
  const newDirs = dirsAfter.filter((n) => !dirsBefore.includes(n));
  const framesOn = configModule.config.frame_extract_enabled !== false;
  const frameFiles = dirsAfter.flatMap((n) =>
    fs.readdirSync(path.join(mdir, n)).filter((f) => /^frame-\d+\.jpg$/.test(f))
  );
  if (framesOn) {
    assert(frameFiles.length >= 4, `关键帧只有 ${frameFiles.length} 张（抽帧开启应 ≥4）`);
  } else {
    assert(newDirs.length === 0, `抽帧关闭却新建了目录（不该有帧目录）：${newDirs.join(', ')}`);
    assert(frameFiles.length === 0, `抽帧关闭却产生了关键帧 ${frameFiles.length} 张`);
  }
  assert(
    fs.readdirSync(mdir).some((f) => /【\d{3}】.+?-副本\./.test(f)),
    '原视频没入库（B1）'
  );

  assert(/【\d{3}】/.test(path.basename(result.file)), '笔记文件名上没有编号');
}

async function caseNumber() {
  const marker = `e2e编号${Date.now()}`;
  await onMessage(mkEvent(`${marker}：编号打标签用例`));
  const file = await waitUntil(() => inboxMd().find((p) => readSafe(p).includes(marker)), 15000);
  assert(file, '编号用例的速记没落盘');
  const code = (path.basename(file).match(/【(\d{3})】/) || [])[1];
  assert(code, '落盘的笔记文件名上没有编号');

  await onMessage(mkEvent(`${code} 插入标签 e2e标签`));
  const r = await waitReceipt('C6 编号打标签', '已给编号', 10000);
  assert(r, '没等到编号打标签回执');
  assert(readSafe(file).includes('e2e标签'), '标签没写回笔记 frontmatter');
}

(async () => {
  CHAT_ID = await findChatId();
  const live = Boolean(CHAT_ID);
  teeFeishu(live);
  log(`回执去向：${live ? `真实发送到会话 ${CHAT_ID.slice(-8)}…（tee 模式）` : '本地捕获（机器人还没有会话）'}`);
  log(`收件箱：${settings.inboxDir} ｜ ASR：${configModule.config.asr.base_url}/${configModule.config.asr.model} ｜ 整理：${configModule.config.llm.base_url}/${configModule.config.llm.model}`);
  fs.mkdirSync(settings.inboxDir, { recursive: true });

  await run('C1 帮助', async () => {
    await onMessage(mkEvent('帮助'));
    assert(await waitReceipt('C1 帮助', '插入标签', 10000), '回执缺 HELP 文案（编号打标签说明）');
  });

  await run('C2 状态', async () => {
    await onMessage(mkEvent('状态'));
    assert(await waitReceipt('C2 状态', '收件箱', 10000), '回执缺状态文案');
  });

  await run('C3 纯文字速记', async () => {
    const marker = `e2e速记${Date.now()}`;
    await onMessage(mkEvent(`${marker}：注入式纯文字速记，验证落盘与编号`));
    const file = await waitUntil(() => inboxMd().find((p) => readSafe(p).includes(marker)), 15000);
    assert(file, '速记没落盘');
    assert(/【\d{3}】/.test(path.basename(file)), '落盘的速记文件名上没有编号');
  });

  await run('C4 抖音真链接', caseDouyin);

  await run('C5a 视频×local（下载→转写→AI→媒体库）', () => caseHandleVideo('local'));
  await run('C5b 视频×auto（cloud 必败→本地兜底）', () => caseHandleVideo('auto'));

  await run('C6 编号打标签', caseNumber);

  const pass = results.filter((r) => r.ok).length;
  log(`\n===== 结果：${pass}/${results.length} PASS =====`);
  for (const r of results) log(`${r.ok ? '✅' : '❌'} ${r.name}${r.err ? ` — ${r.err.slice(0, 200)}` : ''}`);
  const report = { chatId: CHAT_ID, live, results, receipts };
  const rp = path.join(ROOT, 'logs', 'e2e-report.json');
  fs.mkdirSync(path.dirname(rp), { recursive: true });
  fs.writeFileSync(rp, JSON.stringify(report, null, 2));
  log(`报告与回执全文：${rp}`);
  process.exit(pass === results.length ? 0 : 1);
})().catch((e) => {
  console.error('[e2e] 驱动崩溃：', e);
  process.exit(2);
});
