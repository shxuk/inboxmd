const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');

process.env.INBOX_DIR = path.join(os.tmpdir(), `kbinbox-test-inbox-${process.pid}`);

const store = require('../src/store/disk');
const { frameTimes } = require('../src/handlers/video/media');
const asr = require('../src/shared/asr');
const { HELP, receiptFor, FAIL_DEFAULT } = require('../src/ports/copy');
const { detectPlatform } = require('../src/router/platforms');

test('frameTimes：开区间均匀取点避开首尾；无效输入返回空', () => {
  assert.deepStrictEqual(frameTimes(100, 4), [20, 40, 60, 80]);
  assert.deepStrictEqual(frameTimes(10, 1), [5]);
  assert.ok(frameTimes(60, 3).every((t) => t > 0 && t < 60), '首帧（黑屏/片头）与尾帧（片尾卡）都不要');
  assert.deepStrictEqual(frameTimes(0, 4), [], '量不出时长就别抽，不许拿 0 除');
  assert.deepStrictEqual(frameTimes(100, 0), []);
});

test('transcribeAuto：local 整段送；auto 云失败本地兜底必须报 via；cloud 失败就是失败', async () => {
  const local = await asr.transcribeAuto('x.wav', { mode: 'local', localFn: async () => '本地文本' });
  assert.deepStrictEqual(
    { ok: local.ok, text: local.text, via: local.via },
    { ok: true, text: '本地文本', via: 'local' }
  );

  let cloudCalls = 0;
  const auto = await asr.transcribeAuto('x.wav', {
    mode: 'auto',
    asrFn: async () => {
      cloudCalls++;
      return '';
    },
    retries: 0,
    localFn: async () => '兜底文本',
  });
  assert.strictEqual(auto.ok, true);
  assert.strictEqual(auto.text, '兜底文本');
  assert.strictEqual(auto.via, 'local-fallback', '兜底必须让调用方知道（回执要注明）');
  assert.ok(cloudCalls >= 1, '云这边至少真试过一次');

  const cloud = await asr.transcribeAuto('x.wav', { mode: 'cloud', asrFn: async () => '', retries: 0 });
  assert.strictEqual(cloud.ok, false);
  assert.strictEqual(cloud.via, 'cloud');
});

test('uniqueSubdir：同名退让 _2、_3（同名视频的第二篇不许顶掉第一篇的媒体）', () => {
  const parent = path.join(os.tmpdir(), `kbinbox-test-media-${process.pid}`);
  assert.strictEqual(store.uniqueSubdir(parent, '标题'), '标题');
  assert.strictEqual(store.uniqueSubdir(parent, '标题'), '标题_2');
  assert.strictEqual(store.uniqueSubdir(parent, '标题'), '标题_3');
  fs.rmSync(parent, { recursive: true, force: true });
});

test('HELP 只有机械回执与命令，不再提打标签；失败回执按 reason 分类（cookie 失效 / 取流网络 / 故障），不倒 traceback', () => {
  assert.ok(!HELP.includes('标签'), '聊天打标签已删除，帮助里不再教这个');
  assert.ok(!HELP.includes('！！！'), '！！！前缀指令已删除');
  assert.match(HELP, /收到文字【001】已存盘/, '回执是机械的，带编号不带标题');
  assert.ok(!HELP.includes('回填'), '回填随主题索引一起删掉，不该再出现在帮助里');
  assert.ok(!HELP.includes('想法'), '想法暗号已删');

  assert.match(receiptFor({ reason: 'COOKIE_MISSING' }), /cookie 失效/);
  assert.match(receiptFor({ reason: 'COOKIE_EXPIRED' }), /cookie 失效/);
  assert.match(receiptFor({ reason: 'DL_NET' }), /取流网络失败/);
  assert.match(receiptFor({ reason: 'DL_TIMEOUT' }), /取流网络失败/);
  for (const reason of ['NO_VIDEO', 'NO_FFMPEG', 'NO_AUDIO', 'ASR_FAIL', 'DL_FAIL', '莫名其妙的失败']) {
    assert.strictEqual(
      receiptFor({ reason, detail: 'Traceback 长长长' }),
      FAIL_DEFAULT,
      '除 cookie 失效 / 取流网络失败外一律回「故障」，且不回显 detail'
    );
  }
});

test('detectPlatform：B站视频/番剧单集/短链认得出，专栏动态不吞，抖音不受影响', () => {
  const is = (url, key) => assert.strictEqual(detectPlatform(url)?.key || null, key, url);

  is('https://www.bilibili.com/video/BV1GJ411x7h7', 'bilibili');
  is('https://m.bilibili.com/video/BV1GJ411x7h7?p=2', 'bilibili');
  is('https://b23.tv/abcd123', 'bilibili', '短链分享出来的都是视频');
  is('https://www.bilibili.com/bangumi/play/ep123456', 'bilibili');

  is('https://www.bilibili.com/read/cv123456', null, '专栏不是视频，别拖进转写链路');
  is('https://space.bilibili.com/123456', null);

  is('https://www.douyin.com/video/7412345678901234567', 'douyin');
  assert.strictEqual(detectPlatform('https://www.bilibili.com/video/BV1GJ411x7h7').saveDir, 'B站转写');
});

test('enrich：提示词带上两条准则与短标题口径', async () => {
  const { enrich } = require('../src/shared/polish');
  const cfg = require('../src/config').config;
  const orig = cfg.ai_enabled;
  cfg.ai_enabled = true;
  let prompt = '';
  try {
    await enrich('一段内容', {
      chatFn: async (messages) => {
        prompt = String(messages[0].content);
        return JSON.stringify({});
      },
    });
  } finally {
    cfg.ai_enabled = orig;
  }
  assert.match(prompt, /画面信息/, '① 与画面冲突时以画面为准');
  assert.match(prompt, /不要提冲突|不要标注/, '① 只写正确值，不留修正痕迹（"悄悄写"）');
  assert.match(prompt, /数字与日期原样保留/, '② 数字/日期不许被模糊化');
  assert.match(prompt, /10-15 字的短标题/, '一级标题交给 AI 出短标题，不许照抄长标题');
});

test('buildNote：可选 audio / clips 字段仅在传入时渲染（兼容 AI 参考包）', () => {
  const { buildNote } = require('../src/store/note');
  const full = buildNote({
    type: '视频',
    title: '测试视频',
    body: '正文',
    media: '🎞️媒体库/a-副本.mp4',
    audio: '🎞️媒体库/a-原声.m4a',
    clips: '🎞️媒体库/a-副本.clips（2 段）',
    resolution: '720x1280',
  });
  assert.ok(full.includes('audio: "🎞️媒体库/a-原声.m4a"'));
  assert.ok(full.includes('clips: "🎞️媒体库/a-副本.clips（2 段）"'));
  assert.ok(full.includes('| 原声 | 🎞️媒体库/a-原声.m4a |'));
  assert.ok(full.includes('| AI 分片 | 🎞️媒体库/a-副本.clips（2 段） |'));

  const minimal = buildNote({ type: '视频', title: '极简', body: '正文' });
  assert.ok(!minimal.includes('audio:') && !minimal.includes('clips:'));
});

test('media_kit：同源统一取流与预处理单元测试通过', () => {
  const { spawnSync } = require('node:child_process');
  const script = path.join(__dirname, '..', 'src', 'platforms', 'media_kit', 'test_media_kit.py');
  const py = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
  const r = spawnSync(py, [script], { encoding: 'utf8', timeout: 120000 });
  assert.strictEqual(r.status, 0, `${r.stdout || ''}\n${r.stderr || ''}`);
});
