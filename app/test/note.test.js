

const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');

process.env.INBOX_DIR = path.join(os.tmpdir(), `inboxmd-test-inbox-${process.pid}`);

const { safeName, fileName, buildNote, buildMermaid } = require('../src/store/note');
const { extractUrls, detectPlatform } = require('../src/router/platforms');
const { parseContent, extFromContentType, extFromMagic, imageExt } = require('../src/ports/content');
const tmp = require('../src/shared/tmp');
const { resolveRecipient, sessionKey } = require('../src/ports/recipient');
const { buildCard } = require('../src/ports/card');
const { parseSilenceLog, planChunks, retryAsrCall, joinTranscripts } = require('../src/shared/asr');
const { uniquePath, alreadyHandled, forget, saveText } = require('../src/store/disk');
const { extractMeta, probeMedia } = require('../src/handlers/video');
const { transcriptBody, fallbackParagraphs } = require('../src/shared/format');

test('safeName：去掉文件系统不认的字符，并兜底', () => {
  assert.strictEqual(safeName('a/b:c*d?e"f<g>h|i'), 'a b c d e f g h i');
  assert.strictEqual(safeName('   '), '未命名');
  assert.ok(safeName('长'.repeat(200)).length <= 60);
});

test('fileName：直接用已带编号的标题', () => {
  assert.strictEqual(fileName('【001】开会'), '【001】开会.md');
});

test('buildNote：该有的都有，没有的不硬凑', () => {
  const md = buildNote({ type: '速记', title: '开会', body: '明天三点' });
  assert.match(md, /^---\n/);
  assert.match(md, /type: 速记/);
  assert.match(md, /# 开会/);
  assert.match(md, /## 信息表/);
  assert.match(md, /## 全文/);
  assert.ok(!md.includes('## 要点'), '没有要点就不该出现要点小节');
  assert.ok(!md.includes('## 内容流程'), '没有流程节点就不该出现流程小节');
  assert.ok(!md.includes('## 待办'), '没有待办就不该出现待办小节');
});

test('buildNote：要点排在全文之前，流程图由节点拼出', () => {
  const md = buildNote({
    type: '视频',
    title: '甲',
    summary: '乙',
    points: ['**结论**——支撑它的论据'],
    flow: ['开头', '提出问题', '给方案'],
    body: '原文一行',
  });
  assert.match(md, /## 内容流程/);
  assert.match(md, /```mermaid\nflowchart LR/);
  assert.match(md, /n1\["开头"\] --> n2\["提出问题"\]/);
  assert.ok(md.indexOf('## 要点') < md.indexOf('## 全文'), '要点必须排在全文之前');
  assert.ok(md.indexOf('## 信息表') < md.indexOf('## 要点'), '信息表在最前');
});

test('buildMermaid：节点不足两个给空串；引号 / 换行 / 方括号会被清洗', () => {
  assert.strictEqual(buildMermaid(['只有一个']), '', '凑不出流程就不出图');
  assert.strictEqual(buildMermaid([]), '');
  assert.strictEqual(
    buildMermaid(['a"b', '含\n换行', 'c[d]']),
    'flowchart LR\n  n1["ab"] --> n2["含 换行"] --> n3["cd"]',
    '引号 / 换行 / 方括号就地清洗，节点链成一行'
  );
});

test('extractUrls / detectPlatform：认得出抖音，不误伤别的', () => {
  const urls = extractUrls('看这个 https://v.douyin.com/abc123 ，还有 https://example.com/x');
  assert.strictEqual(urls.length, 2);
  assert.strictEqual(detectPlatform(urls[0]).key, 'douyin');
  assert.strictEqual(detectPlatform(urls[1]), null, '没注册的平台应返回 null');
});

test('parseContent：文字 / 图片 / 语音 三种消息体都能拆', () => {
  assert.deepStrictEqual(parseContent('text', '{"text":"hi"}'), { text: 'hi' });
  assert.strictEqual(parseContent('image', '{"image_key":"img_x"}').imageKey, 'img_x');
  assert.strictEqual(parseContent('audio', '{"file_key":"f_x"}').fileKey, 'f_x');
  assert.deepStrictEqual(parseContent('text', '不是 JSON').text, '', '坏 JSON 不该让整条消息丢掉');
});

test('imageExt：按 content-type / 文件头认真实类型（猜错＝笔记里那张图打不开）', () => {
  const jpg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]);
  const png = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(4)]);
  const gif = Buffer.from('GIF89a......', 'latin1');
  const webp = Buffer.concat([Buffer.from('RIFF'), Buffer.alloc(4), Buffer.from('WEBP')]);
  const heic = Buffer.concat([Buffer.alloc(4), Buffer.from('ftypheic')]);

  assert.strictEqual(extFromMagic(jpg), 'jpg');
  assert.strictEqual(extFromMagic(png), 'png');
  assert.strictEqual(extFromMagic(gif), 'gif');
  assert.strictEqual(extFromMagic(webp), 'webp');
  assert.strictEqual(extFromMagic(heic), 'heic');
  assert.strictEqual(extFromMagic(Buffer.from('这不是图片')), '', '认不出就说认不出，别硬猜');
  assert.strictEqual(extFromMagic(Buffer.alloc(0)), '', '空文件不炸');

  assert.strictEqual(extFromContentType('image/jpeg'), 'jpg');
  assert.strictEqual(extFromContentType('image/png; charset=utf-8'), 'png', '带参数的也要认');
  assert.strictEqual(extFromContentType('application/octet-stream'), '', '空话不算依据');

  assert.strictEqual(imageExt(jpg, 'image/png'), 'png', 'content-type 优先');
  assert.strictEqual(imageExt(png, 'application/octet-stream'), 'png', 'content-type 是空话 → 看文件头');
  assert.strictEqual(imageExt(Buffer.from('???'), ''), 'jpg', '实在认不出才兜底 jpg');
});

test('tmp：用完就删；启动清扫只认 inboxmd- 前缀，别人的东西一个不碰', () => {

  const dir = tmp.mkTmpDir('t');
  assert.ok(fs.existsSync(dir), '临时目录要真的建出来');
  assert.ok(path.basename(dir).startsWith('inboxmd-t-'), '名字必须带 inboxmd- 前缀——清扫靠它认人');
  fs.writeFileSync(path.join(dir, 'a.wav'), 'x');
  assert.strictEqual(tmp.cleanDir(dir), true);
  assert.strictEqual(fs.existsSync(dir), false, '整个目录（含里面的文件）一起删掉');
  assert.strictEqual(tmp.cleanDir(''), false, '没目录时别炸');

  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sweep-root-'));
  const mineDir = path.join(root, 'inboxmd-video-abc');
  const mineFile = path.join(root, 'inboxmd-douyin-cookies-123.txt');
  const otherDir = path.join(root, '别人的-目录');
  fs.mkdirSync(mineDir, { recursive: true });
  fs.writeFileSync(path.join(mineDir, 'audio.wav'), 'x'.repeat(10));
  fs.writeFileSync(mineFile, 'cookie');
  fs.mkdirSync(otherDir);
  fs.writeFileSync(path.join(otherDir, '别删我.txt'), 'x');

  const swept = tmp.sweepStale(root);
  assert.strictEqual(swept.dirs, 1, '上一轮留下的目录要清掉');
  assert.strictEqual(swept.files, 1, 'cookie 副本也在清扫范围内');
  assert.ok(swept.bytes >= 16, '顺手报出腾了多少空间');
  assert.strictEqual(fs.existsSync(mineDir), false);
  assert.strictEqual(fs.existsSync(mineFile), false);
  assert.strictEqual(fs.existsSync(otherDir), true, '不是自己前缀的东西一个都不许碰');
  tmp.cleanDir(root);
});

test('resolveRecipient：群聊回 chat_id，私聊回 open_id，拿不到就不回', () => {
  const evt = (chatType) => ({
    sender: { sender_id: { open_id: 'ou_x' } },
    message: { chat_type: chatType, chat_id: 'oc_x' },
  });
  const group = resolveRecipient(evt('group'), evt('group').message);
  assert.deepStrictEqual(group, { idType: 'chat_id', id: 'oc_x' });

  const p2p = resolveRecipient(evt('p2p'), evt('p2p').message);
  assert.deepStrictEqual(p2p, { idType: 'open_id', id: 'ou_x' }, '私聊必须回 open_id');

  assert.strictEqual(resolveRecipient({}, {}), null, '拿不到目标时返回 null，别瞎发');
});

test('sessionKey：群用 chat_id、私聊用 open_id（与回执目标同一个口径）', () => {
  const evt = (chatType) => ({
    sender: { sender_id: { open_id: 'ou_x' } },
    message: { chat_type: chatType, chat_id: 'oc_x' },
  });
  assert.strictEqual(sessionKey(evt('group'), evt('group').message), 'chat_id:oc_x', '群按会话分槽');
  assert.strictEqual(sessionKey(evt('p2p'), evt('p2p').message), 'open_id:ou_x', '私聊按人分槽');
  assert.strictEqual(sessionKey({}, {}), null, '拿不到会话就 null：不占槽，也不因此拒绝谁');
});

test('parseSilenceLog：认得出静音区间，空输入不炸', () => {
  const out =
    '[silencedetect @ 0x1] silence_start: 12.345\n' +
    '[silencedetect @ 0x1] silence_end: 13.5 | silence_duration: 1.155';
  assert.deepStrictEqual(parseSilenceLog(out), [{ start: 12.345, end: 13.5 }]);
  assert.deepStrictEqual(parseSilenceLog(''), []);
});

test('planChunks：每片不超过上限，且总长一片不丢', () => {
  const chunks = planChunks(100, [], { maxSec: 28 });
  assert.ok(chunks.every((c) => c.dur <= 28 + 0.001), '任一片都不得超上限');
  const total = chunks.reduce((s, c) => s + c.dur, 0);
  assert.ok(Math.abs(total - 100) < 0.01, '切完的总长必须还是原来那么长');
});

test('planChunks：有静音点就切在静音中点，别拦腰断词', () => {
  const chunks = planChunks(60, [{ start: 25.6, end: 26.4 }], { maxSec: 28 });
  assert.strictEqual(chunks[0].dur, 26, '第一刀应落在静音中点 26 秒，而不是硬切在 28 秒');
});

test('planChunks：本来就短，不切', () => {
  assert.deepStrictEqual(planChunks(20, [], { maxSec: 28 }), [{ index: 0, start: 0, dur: 20 }]);
  assert.deepStrictEqual(planChunks(0, [], { maxSec: 28 }), [], '量不出时长时返回空计划');
});

test('CHUNK_SEC：默认 25 秒，且永远不超过智谱硬限 30 秒', () => {
  const { CHUNK_SEC } = require('../src/shared/asr');
  assert.ok(CHUNK_SEC > 0 && CHUNK_SEC <= 30, `CHUNK_SEC=${CHUNK_SEC} 超出硬限`);
});

test('retryAsrCall：失败会重试、成功即返回、耗尽才认输', async () => {
  const noSleep = async () => {};

  let n = 0;
  const text = await retryAsrCall(
    async () => {
      n++;
      if (n < 3) throw new Error('HTTP 500');
      return '好了';
    },
    5,
    1,
    noSleep
  );
  assert.strictEqual(text, '好了');
  assert.strictEqual(n, 3, '第三次才成功，就该问三次');

  let m = 0;
  const empty = await retryAsrCall(
    async () => {
      m++;
      throw new Error('HTTP 500');
    },
    2,
    1,
    noSleep
  );
  assert.strictEqual(empty, '');
  assert.strictEqual(m, 3, '重试 2 次 = 总共尝试 3 次');
});

test('joinTranscripts：片界顺接，不在正文里留"每 25 秒一段"的硬换行', () => {

  assert.strictEqual(joinTranscripts(['所以现在的', '东西都非常的多']), '所以现在的东西都非常的多');

  assert.strictEqual(joinTranscripts(['我们来讲一个话', '，就是分段']), '我们来讲一个话，就是分段');

  assert.strictEqual(joinTranscripts(['第一段。', '，第二段']), '第一段。第二段');
  assert.ok(!joinTranscripts(['甲。', '乙。']).includes('\n'), '片界不许出现换行');
  assert.strictEqual(joinTranscripts(['第一段', '', '第二段 。']), '第一段第二段。');
  assert.strictEqual(joinTranscripts([null, '  ', '']), '');
});

test('fallbackParagraphs：按句子攒段，只插空行、不动一个字', () => {
  const text = Array.from({ length: 12 }, (_, i) => `第${i}句话在这里。`).join('');
  const out = fallbackParagraphs(text);
  assert.ok(out.includes('\n\n'), '这么长必须有段落');
  assert.strictEqual(out.replace(/\s+/g, ''), text, '只许插空行，不许动字');
  assert.ok(out.split('\n\n').every((p) => p.length <= 210), '每段别太长');
  assert.strictEqual(fallbackParagraphs('   '), '', '空输入不炸');
});

test('transcriptBody：纯机械分段——只插空行，一个字都不动；开关关掉就原样', () => {
  const src = '第一句话比较长一点。第二句话也不短。'.repeat(20);
  const out = transcriptBody(src);
  assert.ok(out.includes('\n\n'), '长文要分段');
  assert.strictEqual(out.replace(/\s+/g, ''), src, '只许插空行，不许动字');
  assert.strictEqual(transcriptBody('   '), '', '空输入不炸');

  const cfg = require('../src/config').config;
  const origin = cfg.format_enabled;
  cfg.format_enabled = false;
  try {
    assert.strictEqual(transcriptBody(src), src, '开关关掉 → 原样返回（不做任何加工）');
  } finally {
    cfg.format_enabled = origin;
  }
});

test('enrich：ai_enabled 关掉＝一次 LLM 都不调；开着才整理', async () => {
  const { enrich } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const orig = cfg.ai_enabled;
  let called = 0;
  const chatFn = async () => {
    called++;
    return JSON.stringify({ title: '甲', summary: '乙', points: ['丙'] });
  };
  try {
    cfg.ai_enabled = false;
    const off = await enrich('一段内容', { chatFn });
    assert.strictEqual(called, 0, '关掉后不许调 LLM');
    assert.deepStrictEqual(
      off,
      { title: '', summary: '', points: [], flow: [] },
      '返回空壳（只留标题/摘要/要点/流程），正文照样落盘'
    );

    cfg.ai_enabled = true;
    const on = await enrich('一段内容', { chatFn });
    assert.strictEqual(called, 1, '开着时照常整理');
    assert.strictEqual(on.title, '甲');
  } finally {
    cfg.ai_enabled = orig;
  }
});

test('buildCard：标题/摘要/要点/按钮各就各位', () => {
  const card = buildCard({
    title: '明星塌房',
    summary: '某明星代言翻车',
    points: ['要点一', '要点二'],
    url: 'https://v.douyin.com/abc/',
    file: '【001】明星塌房.md',
  });
  assert.strictEqual(card.header.title.content, '明星塌房');
  const json = JSON.stringify(card);
  assert.match(json, /📌 摘要/);
  assert.match(json, /要点一/);
  assert.match(json, /🔗 打开原视频/);
  assert.match(json, /📄 全文/);
  const action = card.elements.at(-1);
  assert.strictEqual(action.tag, 'action', '按钮应是最后一个元素');
  assert.deepStrictEqual(action.actions[1].value, { t: 'full', f: '【001】明星塌房.md' }, '全文按钮带文件名');
});

test('buildCard：没数据就不硬凑（空摘要不出现摘要块）', () => {
  const card = buildCard({ title: '只有标题' });
  assert.strictEqual(card.elements.length, 0);
  assert.ok(!JSON.stringify(card).includes('📌'));
});

test('buildCard：字段类型不对也不炸（AI 返回脏数据的情况）', () => {
  const card = buildCard({ title: 'x', points: '不是数组' });
  assert.strictEqual(card.elements.length, 0);
});

test('uniquePath：同名不覆盖，依次退让为 _2、_3', () => {
  const taken = new Set([path.join('收件箱', '【003】缓存.md')]);
  const exists = (p) => taken.has(p);

  const p2 = uniquePath('收件箱', '【003】缓存.md', exists);
  assert.strictEqual(p2, path.join('收件箱', '【003】缓存_2.md'), '第一次冲突应退到 _2');

  taken.add(p2);
  const p3 = uniquePath('收件箱', '【003】缓存.md', exists);
  assert.strictEqual(p3, path.join('收件箱', '【003】缓存_3.md'), '_2 也被占了就退到 _3');

  assert.strictEqual(
    uniquePath('收件箱', '【004】标题.md', exists),
    path.join('收件箱', '【004】标题.md'),
    '没有冲突就不加序号'
  );

  const t2 = new Set([path.join('a', 'README'), path.join('a', 'x.tar.gz'), path.join('a', 'y_2.md')]);
  const e2 = (p) => t2.has(p);
  assert.strictEqual(uniquePath('a', 'README', e2), path.join('a', 'README_2'), '无扩展名：序号缀在末尾');
  assert.strictEqual(uniquePath('a', 'x.tar.gz', e2), path.join('a', 'x.tar_2.gz'), '多点名：只让最后一段扩展名');
  assert.strictEqual(uniquePath('a', 'y_2.md', e2), path.join('a', 'y_2_2.md'), '已含 _2：继续退让');
});

test('去重：重复消息跳过；撤下之后能再进来（处理失败重试用）', () => {
  assert.strictEqual(alreadyHandled('m1'), false, '第一次见：放行');
  assert.strictEqual(alreadyHandled('m1'), true, '第二次见：跳过');
  forget('m1');
  assert.strictEqual(alreadyHandled('m1'), false, '撤下后应能再进来');
});

test('去重上限：超限淘汰最早的，不是整表清空', () => {
  for (let i = 0; i < 20000; i++) alreadyHandled(`bulk-${i}`);
  alreadyHandled('bulk-new'); 
  assert.strictEqual(alreadyHandled('bulk-1'), true, '其余记录必须还在（没被整表清空）');
  assert.strictEqual(alreadyHandled('bulk-new'), true, '刚进来的新记录必须还在');
  assert.strictEqual(alreadyHandled('bulk-0'), false, '最早的那条应被淘汰');

});

test('saveText 集成：真落盘也不覆盖（将来有人回退 uniquePath，这条会拦住）', () => {
  const dir = process.env.INBOX_DIR;
  try {
    const f1 = saveText('', '【003】集成.md', 'A');
    const f2 = saveText('', '【003】集成.md', 'B');
    assert.strictEqual(path.basename(f1), '【003】集成.md');
    assert.strictEqual(path.basename(f2), '【003】集成_2.md');
    assert.strictEqual(fs.readFileSync(f1, 'utf8'), 'A', '第一份内容不得被覆盖');
    assert.strictEqual(fs.readFileSync(f2, 'utf8'), 'B');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('extractMeta：多行标题折叠成一行、昵称优先、文案保留', () => {
  const m = extractMeta({
    title: '第一行标题\n第二行内容\n明星...',
    channel: '示例博主',
    uploader: '123456789',
    description: '完整\n文案：含项目地址',
  });
  assert.strictEqual(m.title, '第一行标题 第二行内容 明星...', '换行必须折叠、内容不得丢');
  assert.strictEqual(m.channel, '示例博主', '昵称优先于抖音号');
  assert.strictEqual(m.desc, '完整 文案：含项目地址');

  const m2 = extractMeta({ title: 'T', uploader: '123456789' });
  assert.strictEqual(m2.channel, '123456789', '拿不到昵称时退回抖音号');
  assert.deepStrictEqual(extractMeta(undefined), { title: '', channel: '', desc: '' });
});

test('buildNote：博主与完整文案进 frontmatter；与标题相同则不重复', () => {
  const md = buildNote({
    type: '视频',
    title: '标题甲',
    body: 'x',
    channel: '示例博主',
    desc: '完整文案：冒号、"引号"都要好',
  });
  assert.ok(md.includes('channel: "示例博主"'));
  assert.ok(md.includes('desc: "完整文案：冒号、\\"引号\\"都要好"'), '引号须做 YAML 转义');

  const same = buildNote({ type: '视频', title: '标题甲', body: 'x', desc: '标题甲' });
  assert.ok(!same.includes('desc:'), '文案与标题一字不差就不重复存');
  const none = buildNote({ type: '速记', title: 't', body: 'x' });
  assert.ok(!none.includes('channel:') && !none.includes('desc:'), '非视频类不出现这两个字段');
});

test('buildNote：时长 / 分辨率进 frontmatter；编号只落在标题上，不进 frontmatter', () => {
  const md = buildNote({
    type: '视频',
    title: '标题甲',
    body: 'x',
    duration: '05:12',
    resolution: '1920x1080',
    number: '001',
  });
  assert.ok(md.includes('duration: "05:12"'));
  assert.ok(md.includes('resolution: "1920x1080"'));
  assert.ok(md.includes('# 【001】标题甲'), '编号落在 H1 标题上');
  assert.ok(!md.includes('number:'), '编号不再写进 frontmatter');

  const none = buildNote({ type: '速记', title: 't', body: 'x' });
  assert.ok(
    !none.includes('duration:') && !none.includes('resolution:') && !none.includes('number:'),
    '没探到 / 没分配就空着，别写空字段占位'
  );
  assert.ok(none.includes('tags: []'), 'tags 字段保留，但默认空着（AI 不再打标签）');
});

test('probeMedia：认不得的文件返回空表、绝不抛（它只是锦上添花，不许影响转写）', async () => {
  assert.deepStrictEqual(await probeMedia(path.join(os.tmpdir(), 'inboxmd-不存在-abc123.mp4')), {});
});

test('number：三位编号，从 001 起递增；格式不对一律不认', () => {
  const number = require('../src/store/number');
  assert.strictEqual(number.codeFor(1), '001');
  assert.strictEqual(number.codeFor(12), '012');
  assert.strictEqual(number.codeFor(123), '123');
  assert.strictEqual(number.codeFor(1234), '1234', '超过 999 就自然进位到四位');
  assert.strictEqual(number.parse('1'), 1);
  assert.strictEqual(number.parse('001'), 1);
  assert.strictEqual(number.parse('12'), 12);
  assert.strictEqual(number.parse('0'), null, '序号从 1 起');
  assert.strictEqual(number.parse('abc'), null);
  assert.strictEqual(number.parse(undefined), null);
});

test('number.codeIn：从文件名里认编号，认不出就空串', () => {
  const number = require('../src/store/number');
  assert.strictEqual(number.codeIn('【012】标题.md'), '012');
  assert.strictEqual(number.codeIn('普通.md'), '');
});

test('note：标题统一截 15 字（卡片标题 / H1 / 文件名同源）', () => {
  const note = require('../src/store/note');
  assert.strictEqual(note.TITLE_CAP, 15);
  const long = '一二三四五六七八九十一二三四五六七八九十';
  assert.strictEqual(note.displayTitle('010', long), '【010】一二三四五六七八九十一二三四五');
  assert.strictEqual(note.displayTitle('010', '短标题'), '【010】短标题');
});

test('note：buildNote 支持初始 tags（抖音 desc 提取的话题直接进 frontmatter）', () => {
  const { buildNote } = require('../src/store/note');
  const md = buildNote({ type: '视频', title: 't', body: 'x', tags: ['AI工具', '独立开发'] });
  assert.ok(md.includes('tags: [AI工具, 独立开发]'));
  const none = buildNote({ type: '速记', title: 't', body: 'x' });
  assert.ok(none.includes('tags: []'), '没标签就还是空数组');
});

test('video.extractTags：从 desc 里抠 #话题 当初始标签，去重', () => {
  const { extractTags } = require('../src/handlers/video');
  assert.deepStrictEqual(
    extractTags('…… #AI工具 #独立开发 #程序员 #AI工具 部分场景由AI生成。'),
    ['AI工具', '独立开发', '程序员']
  );
  assert.deepStrictEqual(extractTags('没有任何话题的文案'), []);
  assert.deepStrictEqual(extractTags('#带英文 #python3 混排'), ['带英文', 'python3']);
});

test('buildCard：来源 / 博主 / 时长一行带出，空的自动省略', () => {
  const card = buildCard({ title: '标题', origin: 'B站', channel: '某某UP', duration: '94:05' });
  const text = card.elements[0].text.content;
  assert.match(text, /来源\*\*：B站/);
  assert.match(text, /博主\*\*：某某UP/);
  assert.match(text, /时长\*\*：94:05/);

  const onlyOrigin = buildCard({ title: '标题', origin: '抖音' });
  assert.strictEqual(onlyOrigin.elements.length, 1);
  assert.ok(!JSON.stringify(onlyOrigin).includes('博主'));
});

test('buildNote：音频类原片标签写成「原音频」，默认仍是「原片」', () => {
  const audio = buildNote({ type: '视频', title: 't', body: 'x', media: '🎞️媒体库/a.m4a', mediaLabel: '原音频' });
  assert.ok(audio.includes('| 原音频 | 🎞️媒体库/a.m4a |'));
  const video = buildNote({ type: '视频', title: 't', body: 'x', media: '🎞️媒体库/a.mp4' });
  assert.ok(video.includes('| 原片 | 🎞️媒体库/a.mp4 |'));
});

test('enrich：429 之类的失败会退避重试，成功即返回整理结果', async () => {
  const { enrich } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const orig = cfg.ai_enabled;
  cfg.ai_enabled = true;
  let calls = 0;
  try {
    const r = await enrich('一段内容', {
      retries: 1,
      retryDelayMs: 0,
      chatFn: async () => {
        calls += 1;
        if (calls === 1) throw new Error('HTTP 429 该模型当前访问量过大');
        return JSON.stringify({ title: '重试成功', summary: '摘要', points: ['一'], flow: [] });
      },
    });
    assert.strictEqual(calls, 2, '第一次失败后应再试一次');
    assert.strictEqual(r.title, '重试成功');
    assert.strictEqual(r.summary, '摘要');
  } finally {
    cfg.ai_enabled = orig;
  }
});

test('enrich：JSON 裹在 ```json 围栏里（带 BOM / 首尾空白）也能解析出要点与流程', async () => {
  const { enrich } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const orig = cfg.ai_enabled;
  cfg.ai_enabled = true;
  try {
    const body = JSON.stringify({ title: '围栏标题', summary: '摘要', points: ['**结论**'], flow: ['开头', '结论'] });
    const raw = `\uFEFF  \`\`\`json\n${body}\n\`\`\`  \n`;
    const r = await enrich('一段内容', { chatFn: async () => raw });
    assert.strictEqual(r.title, '围栏标题');
    assert.deepStrictEqual(r.points, ['**结论**']);
    assert.deepStrictEqual(r.flow, ['开头', '结论']);
  } finally {
    cfg.ai_enabled = orig;
  }
});

test('enrich：首次不是合法 JSON 时补一次「只输出 JSON」，补救成功不降级；补救也失败才退回空结果', async () => {
  const { enrich } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const orig = cfg.ai_enabled;
  cfg.ai_enabled = true;
  try {
    let calls = 0;
    let repairPrompt = '';
    const ok = await enrich('一段内容', {
      chatFn: async (messages) => {
        calls += 1;
        if (calls === 1) return '好的，以下是整理结果：\n```json\n{"title":"坏的","points":["一"]}\n```';
        repairPrompt = String(messages[0].content);
        return JSON.stringify({ title: '补救成功', summary: '', points: ['二'], flow: ['甲', '乙'] });
      },
    });
    assert.strictEqual(calls, 2, '解析失败后应补调一次');
    assert.match(repairPrompt, /只输出修正后的 JSON/, '补救提示要明确要求纯 JSON');
    assert.strictEqual(ok.title, '补救成功');
    assert.deepStrictEqual(ok.points, ['二']);
    assert.deepStrictEqual(ok.flow, ['甲', '乙']);

    const bad = await enrich('一段内容', { chatFn: async () => '完全不是 JSON' });
    assert.deepStrictEqual(bad, { title: '', summary: '', points: [], flow: [] }, '补救也失败才降级');
  } finally {
    cfg.ai_enabled = orig;
  }
});

test('formatTranscript：开关控制、剥代码围栏、合并校对清单、异常/失败回退原分段', async () => {
  const { formatTranscript, splitChunks } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const origAi = cfg.ai_enabled;
  const origFmt = cfg.format_enabled;
  const longText = '第一句关于AI生产力的话。'.repeat(12);
  try {
    cfg.format_enabled = false;
    assert.strictEqual(await formatTranscript(longText, { chatFn: async () => '不应调用' }), longText);

    cfg.format_enabled = true;
    cfg.ai_enabled = false;
    assert.strictEqual(await formatTranscript(longText, { chatFn: async () => '不应调用' }), fallbackParagraphs(longText));

    cfg.ai_enabled = true;
    const ok = await formatTranscript(longText, {
      chatFn: async (_msgs, opts) => {
        assert.strictEqual(opts.json, false, '全文排版走纯文本返回，不强制 JSON');
        return `\`\`\`markdown\n**${longText}**\n\n> **ASR 校对**：I能 → AI能\n\`\`\``;
      },
    });
    assert.ok(ok.startsWith('**第一句'), '剥除 markdown 围栏');
    assert.ok(ok.endsWith('> **ASR 校对**：I能 → AI能'), '保留并规范化校对说明');

    const tooShort = await formatTranscript(longText, { chatFn: async () => '太短了' });
    assert.strictEqual(tooShort, fallbackParagraphs(longText), '模型偷懒缩写应回退原分段');

    const failed = await formatTranscript(longText, {
      retries: 0,
      chatFn: async () => {
        throw new Error('HTTP 500');
      },
    });
    assert.strictEqual(failed, fallbackParagraphs(longText), '调用失败应回退原分段');

    const multi = splitChunks('甲。'.repeat(40), 30);
    assert.ok(multi.length >= 2, '超长文本按上限分块');
    const merged = await formatTranscript('甲。'.repeat(40), {
      maxChars: 30,
      chatFn: async (msgs) => {
        const rawChunk = String(msgs[0].content).split('原文：\n')[1] || '';
        return `${rawChunk}\n\n> **ASR 校对**：I能 → AI能；发生 → 发声`;
      },
    });
    assert.strictEqual((merged.match(/> \*\*ASR 校对\*\*/g) || []).length, 1, '多块校对说明去重合并到文末');
  } finally {
    cfg.ai_enabled = origAi;
    cfg.format_enabled = origFmt;
  }
});

