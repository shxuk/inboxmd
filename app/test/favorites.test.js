const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const TMP_STATE = fs.mkdtempSync(path.join(os.tmpdir(), 'kbinbox-fav-state-'));
process.env.STATE_DIR = TMP_STATE;

const configModule = require('../src/config');
configModule.settings.stateDir = TMP_STATE;

const stateStore = require('../src/store/state');
const { createDouyinFavoritesWatcher, MAX_RETRY } = require('../src/watchers/douyinFavorites');

function makeEnv(overrides = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kbinbox-fav-case-'));
  configModule.settings.stateDir = dir;
  stateStore.resetCache();

  const handledCalls = [];
  const cards = [];
  const texts = [];
  let nowMs = Date.parse('2026-12-25T09:00:00+08:00');
  let manualBusy = false;
  let listResult = { ok: true, folder: { collects_id: '7723028093203552034', name: '下载' }, items: [] };
  let videoHandler = async ({ url }) => ({
    ok: true,
    file: `/data/抖音转写/${url.split('/').pop()}.md`,
    title: '【042】测试标题',
    videoId: url.split('/').pop(),
    brief: { title: '【042】测试标题', summary: '摘要', points: ['p1'], url, origin: '抖音' },
  });

  const cfg = {
    enabled: true,
    folderName: '下载',
    pollMinutes: 10,
    maxPerRound: 3,
    pageLimit: 5,
    baselinePageLimit: 20,
    notifyOnSuccess: true,
    notifyOnError: true,
    alertCooldownHours: 12,
    ...(overrides.cfg || {}),
  };

  const watcher = createDouyinFavoritesWatcher({
    stateStore,
    getConfig: () => cfg,
    listFn: overrides.listFn || (async () => listResult),
    handleVideoFn: async (args) => {
      handledCalls.push(args);
      return videoHandler(args);
    },
    notifyCardFn: async (target, card) => {
      cards.push({ target, card });
      return true;
    },
    notifyTextFn: async (target, text) => {
      texts.push({ target, text });
      return true;
    },
    discoverRecipientFn: async () => ({ idType: 'chat_id', id: 'oc_test_group' }),
    isManualBusyFn: () => manualBusy,
    nowFn: () => nowMs,
  });

  return {
    dir,
    watcher,
    handledCalls,
    cards,
    texts,
    setList: (r) => (listResult = r),
    setVideoHandler: (fn) => (videoHandler = fn),
    setManualBusy: (v) => (manualBusy = v),
    advanceHours: (h) => (nowMs += h * 3600 * 1000),
    cleanup: () => fs.rmSync(dir, { recursive: true, force: true }),
  };
}

test('douyinFavorites：首次基线只记录历史作品，绝不触发转写', async () => {
  const env = makeEnv();
  try {
    env.setList({
      ok: true,
      folder: { collects_id: '7723028093203552034', name: '下载' },
      items: [
        { aweme_id: '7691276817835085099', desc: '水球泡视频', is_video: true, url: 'https://www.douyin.com/video/7691276817835085099' },
      ],
    });
    const r1 = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(r1.ok, true);
    assert.strictEqual(r1.baseline, true);
    assert.strictEqual(r1.baselineCount, 1);
    assert.strictEqual(env.handledCalls.length, 0, '基线轮次严禁调用 handleVideo');
    assert.strictEqual(env.cards.length, 0);

    // 验证状态已落盘且可读
    const raw = JSON.parse(fs.readFileSync(path.join(env.dir, 'state.json'), 'utf8'));
    assert.strictEqual(raw.folderIdsByName['下载'], '7723028093203552034');
    assert.strictEqual(raw.folders['douyin:7723028093203552034'].initialized, true);
    assert.strictEqual(raw.handledVideos['douyin:7691276817835085099'].source, 'baseline');

    // 第二轮无新增，仍不转写
    const r2 = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(r2.ok, true);
    assert.strictEqual(r2.processed, 0);
    assert.strictEqual(env.handledCalls.length, 0);
  } finally {
    env.cleanup();
  }
});

test('douyinFavorites：增量新视频触发转写与飞书卡片，图文跳过，跨入口去重生效', async () => {
  const env = makeEnv();
  try {
    env.setList({
      ok: true,
      folder: { collects_id: 'fid1', name: '下载' },
      items: [{ aweme_id: 'old1', desc: '旧视频', is_video: true, url: 'https://www.douyin.com/video/old1' }],
    });
    await env.watcher.runOnce({ trigger: 'timer' });

    // 手动入口先处理了 manual1
    stateStore.markVideoHandled('douyin:manual1', { source: 'manual', title: '手动投递过' });

    // 收藏夹里新增：new1（视频）、img1（图文）、manual1（手动已处理）
    env.setList({
      ok: true,
      folder: { collects_id: 'fid1', name: '下载' },
      items: [
        { aweme_id: 'new1', desc: '新视频', is_video: true, url: 'https://www.douyin.com/video/new1' },
        { aweme_id: 'img1', desc: '图文笔记', is_video: false, url: 'https://www.douyin.com/video/img1' },
        { aweme_id: 'manual1', desc: '手动已转写', is_video: true, url: 'https://www.douyin.com/video/manual1' },
        { aweme_id: 'old1', desc: '旧视频', is_video: true, url: 'https://www.douyin.com/video/old1' },
      ],
    });
    const r = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(r.ok, true);
    assert.strictEqual(r.processed, 1);
    assert.strictEqual(r.skipped, 1);
    assert.strictEqual(env.handledCalls.length, 1);
    assert.ok(env.handledCalls[0].url.includes('new1'));
    assert.strictEqual(env.cards.length, 1);
    assert.strictEqual(env.cards[0].target.id, 'oc_test_group');
    assert.strictEqual(stateStore.getVideoRecord('douyin:img1').source, 'skipped');
    assert.strictEqual(stateStore.getVideoRecord('douyin:new1').source, 'favorites');

    // 再跑一轮绝不重复转写
    const rAgain = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(rAgain.processed, 0);
    assert.strictEqual(env.handledCalls.length, 1);
  } finally {
    env.cleanup();
  }
});

test('douyinFavorites：Cookie 失效告警 12h 冷却，手动任务进行中定时器让步，瞬态失败满 3 次停止重试', async () => {
  const env = makeEnv();
  try {
    env.setList({ ok: false, reason: 'COOKIE_EXPIRED', detail: 'expired' });
    await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(env.texts.length, 1, '首次失效发告警');
    assert.match(env.texts[0].text, /cookie 失效/);

    env.advanceHours(2);
    await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(env.texts.length, 1, '冷却期内不重复刷屏');

    env.advanceHours(11);
    await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(env.texts.length, 2, '超过冷却期再发一次');

    // 恢复正常建基线
    env.setList({ ok: true, folder: { collects_id: 'fid2', name: '下载' }, items: [] });
    await env.watcher.runOnce({ trigger: 'timer' });

    // 手动任务进行中 → 定时器让步
    env.setManualBusy(true);
    const busyRes = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(busyRes.skipped, true);
    assert.strictEqual(busyRes.reason, 'MANUAL_BUSY');
    env.setManualBusy(false);

    // 瞬态失败达到 MAX_RETRY 后发通知并停止重试
    env.setList({
      ok: true,
      folder: { collects_id: 'fid2', name: '下载' },
      items: [{ aweme_id: 'flaky1', desc: '老是失败', is_video: true, url: 'https://www.douyin.com/video/flaky1' }],
    });
    env.setVideoHandler(async () => ({ ok: false, reason: 'DL_NET', detail: 'reset' }));
    for (let i = 0; i < MAX_RETRY + 2; i++) {
      await env.watcher.runOnce({ trigger: 'timer' });
    }
    assert.strictEqual(env.handledCalls.length, MAX_RETRY, '超过最大重试次数不再请求');
    assert.ok(env.texts.some((t) => t.text.includes('连续失败')));
  } finally {
    env.cleanup();
  }
});

test('douyinFavorites：多收藏夹按模式分流（both / video_only / transcript_only）', async () => {
  const folderMap = {
    全部: {
      folder: { collects_id: 'f_both', name: '全部' },
      items: [{ aweme_id: 'v_both_1', desc: '双模式视频', is_video: true, url: 'https://www.douyin.com/video/v_both_1' }],
    },
    只存视频: {
      folder: { collects_id: 'f_vid', name: '只存视频' },
      items: [{ aweme_id: 'v_only_1', desc: '仅视频', is_video: true, url: 'https://www.douyin.com/video/v_only_1' }],
    },
    只转文字: {
      folder: { collects_id: 'f_txt', name: '只转文字' },
      items: [{ aweme_id: 't_only_1', desc: '仅文字', is_video: true, url: 'https://www.douyin.com/video/t_only_1' }],
    },
  };
  let phase = 'baseline';
  const env = makeEnv({
    cfg: {
      maxPerRound: 10,
      folders: [
        { name: '全部', mode: 'both' },
        { name: '只存视频', mode: 'video_only' },
        { name: '只转文字', mode: 'transcript_only' },
      ],
    },
    listFn: async ({ folderName }) => {
      const entry = folderMap[folderName];
      return {
        ok: true,
        folder: entry.folder,
        items: phase === 'baseline' ? [] : entry.items,
      };
    },
  });
  try {
    const r0 = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(r0.ok, true);
    assert.strictEqual(r0.baseline, true);
    assert.strictEqual(env.handledCalls.length, 0);

    phase = 'delta';
    const r1 = await env.watcher.runOnce({ trigger: 'timer' });
    assert.strictEqual(r1.ok, true);
    assert.strictEqual(r1.processed, 3);
    assert.strictEqual(env.handledCalls.length, 3);

    const byUrl = Object.fromEntries(env.handledCalls.map((c) => [c.url.split('/').pop(), c]));
    assert.strictEqual(byUrl.v_both_1.keepVideo, true);
    assert.strictEqual(byUrl.v_both_1.transcribe, true);
    assert.strictEqual(byUrl.v_only_1.keepVideo, true);
    assert.strictEqual(byUrl.v_only_1.transcribe, false);
    assert.strictEqual(byUrl.t_only_1.keepVideo, false);
    assert.strictEqual(byUrl.t_only_1.transcribe, true);
  } finally {
    env.cleanup();
  }
});

test.after(() => {
  fs.rmSync(TMP_STATE, { recursive: true, force: true });
});
