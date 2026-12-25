const fs = require('fs');
const path = require('path');

const configModule = require('../config');
const { settings } = configModule;
const { run } = require('../shared/run');
const log = require('../shared/log');
const stateStore = require('../store/state');
const { buildCard } = require('../ports/card');
const { detectPlatform } = require('../router/platforms');
const { handleVideo } = require('../handlers/video');

const PYTHON = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
const FAVORITES_SCRIPT = path.join(__dirname, '..', 'platforms', 'douyin', 'favorites.py');
const FAVORITES_TIMEOUT = 60000;
const MAX_RETRY = 3;
const INITIAL_DELAY_MS = 5000;

const VALID_MODES = new Set(['both', 'video_only', 'transcript_only']);

const DEFAULTS = {
  enabled: false,
  folder_name: '下载',
  mode: 'both',
  poll_minutes: 30,
  max_per_round: 3,
  page_limit: 5,
  baseline_page_limit: 20,
  notify_on_success: true,
  notify_on_error: true,
  alert_cooldown_hours: 12,
};

function normalizeMode(raw) {
  const m = String(raw || 'both').trim().toLowerCase();
  return VALID_MODES.has(m) ? m : 'both';
}

function modeFlags(mode) {
  const m = normalizeMode(mode);
  if (m === 'video_only') return { keepVideo: true, transcribe: false, label: '仅下载视频' };
  if (m === 'transcript_only') return { keepVideo: false, transcribe: true, label: '仅转写文字' };
  return { keepVideo: true, transcribe: true, label: '下载+转写' };
}

function normalizeFolders(raw = {}) {
  if (Array.isArray(raw.folders) && raw.folders.length) {
    const out = [];
    for (const entry of raw.folders) {
      if (typeof entry === 'string') {
        const name = entry.trim();
        if (name) out.push({ name, mode: normalizeMode(raw.mode) });
      } else if (entry && typeof entry === 'object') {
        const name = String(entry.name || entry.folder_name || '').trim();
        if (name && entry.enabled !== false) {
          out.push({ name, mode: normalizeMode(entry.mode || raw.mode) });
        }
      }
    }
    if (out.length) return out;
  }
  const fallbackName = String(raw.folder_name || raw.folderName || DEFAULTS.folder_name).trim();
  return fallbackName ? [{ name: fallbackName, mode: normalizeMode(raw.mode) }] : [];
}

function readFavConfig() {
  const raw = (configModule.config && configModule.config.douyin_favorites) || {};
  const folders = normalizeFolders(raw);
  return {
    enabled: Boolean(raw.enabled),
    folderName: folders[0] ? folders[0].name : '',
    folders,
    pollMinutes: Math.max(1, Number(raw.poll_minutes) || DEFAULTS.poll_minutes),
    maxPerRound: Math.max(1, Number(raw.max_per_round) || DEFAULTS.max_per_round),
    pageLimit: Math.max(1, Number(raw.page_limit) || DEFAULTS.page_limit),
    baselinePageLimit: Math.max(1, Number(raw.baseline_page_limit) || DEFAULTS.baseline_page_limit),
    notifyOnSuccess: raw.notify_on_success !== false,
    notifyOnError: raw.notify_on_error !== false,
    alertCooldownHours: Math.max(1, Number(raw.alert_cooldown_hours) || DEFAULTS.alert_cooldown_hours),
  };
}

function lastLine(out) {
  const lines = String(out || '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  return lines.length ? lines[lines.length - 1] : '';
}

function cookieFileUsable(p) {
  if (!p) return false;
  try {
    const st = fs.statSync(p);
    return st.isFile() && st.size > 0;
  } catch {
    return false;
  }
}

async function defaultListFavorites({ folderName, folderId, pageLimit }) {
  const cookiePath = settings.douyinCookies;
  if (!cookieFileUsable(cookiePath)) {
    return { ok: false, reason: 'COOKIE_MISSING', detail: '未配置可用的 DOUYIN_COOKIES' };
  }
  const args = [FAVORITES_SCRIPT, '--cookies', cookiePath, '--page-limit', String(pageLimit || 5)];
  if (folderId) args.push('--folder-id', String(folderId));
  if (folderName) args.push('--folder', String(folderName));

  let stdout = '';
  try {
    ({ stdout } = await run(PYTHON, args, { timeout: FAVORITES_TIMEOUT }));
  } catch (e) {
    try {
      const parsed = JSON.parse(lastLine(e.stdout));
      if (parsed && parsed.ok === false) {
        const reason = parsed.reason === 'NEED_COOKIE' ? 'COOKIE_EXPIRED' : parsed.reason || 'DL_FAIL';
        return { ok: false, reason, detail: parsed.detail || reason };
      }
    } catch {
      // ignore
    }
    const detail = String(e.stderr || e.stdout || e.message || '').slice(0, 600);
    return { ok: false, reason: /timed out/i.test(detail) ? 'DL_TIMEOUT' : 'DL_FAIL', detail };
  }
  try {
    const parsed = JSON.parse(lastLine(stdout));
    if (!parsed || typeof parsed !== 'object') {
      return { ok: false, reason: 'DL_FAIL', detail: '收藏夹侧车返回空 JSON' };
    }
    if (!parsed.ok) {
      const reason = parsed.reason === 'NEED_COOKIE' ? 'COOKIE_EXPIRED' : parsed.reason || 'DL_FAIL';
      return { ok: false, reason, detail: parsed.detail || reason };
    }
    return parsed;
  } catch {
    return { ok: false, reason: 'DL_FAIL', detail: `收藏夹侧车输出不可解析：${String(stdout).slice(-200)}` };
  }
}

function formatClock(iso) {
  if (!iso) return '未检查';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '未知';
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function createDouyinFavoritesWatcher(deps = {}) {
  const store = deps.stateStore || stateStore;
  const getConfig = deps.getConfig || readFavConfig;
  const listFn = deps.listFn || defaultListFavorites;
  const handleVideoFn = deps.handleVideoFn || handleVideo;
  const notifyCardFn = deps.notifyCardFn || ((target, card) => require('../ports/feishu').replyCard(target, card));
  const notifyTextFn = deps.notifyTextFn || ((target, text) => require('../ports/feishu').replyText(target, text));
  const discoverRecipientFn = deps.discoverRecipientFn || (() => require('../ports/feishu').discoverDefaultRecipient());
  const isManualBusyFn = deps.isManualBusyFn || (() => false);
  const inFlightSet = deps.inFlightSet || new Set();
  const nowFn = deps.nowFn || (() => Date.now());
  const douyinPlatform = deps.platform || detectPlatform('https://www.douyin.com/video/1234567890');

  let running = false;
  let timer = null;
  let initTimer = null;
  let currentIntervalMs = 0;

  async function resolveTarget(replyTo) {
    if (replyTo && replyTo.id && replyTo.idType) return replyTo;
    const saved = store.getRecipient();
    if (saved) return saved;
    const discovered = await discoverRecipientFn();
    if (discovered) {
      store.setRecipient(discovered);
      return discovered;
    }
    return null;
  }

  async function maybeAlert({ cfg, folderKey, reason, message, replyTo }) {
    if (!cfg.notifyOnError) return false;
    const fState = store.getFolderState(folderKey);
    const nowMs = nowFn();
    const cooldownMs = cfg.alertCooldownHours * 3600 * 1000;
    const lastAt = fState.lastAlertAt ? Date.parse(fState.lastAlertAt) : 0;
    if (lastAt && nowMs - lastAt < cooldownMs) {
      return false;
    }
    const target = await resolveTarget(replyTo);
    if (!target) {
      log.warn(`抖音收藏夹告警未能发送（拿不到飞书通知目标）：${message}`);
      return false;
    }
    const ok = await notifyTextFn(target, message);
    if (ok) {
      store.updateFolderState(folderKey, {
        lastAlertAt: new Date(nowMs).toISOString(),
        lastAlertReason: reason,
      });
    }
    return Boolean(ok);
  }

  async function runSingleFolder({ cfg, folderSpec, trigger, replyTo, remainingBudget }) {
    const folderTargetName = folderSpec.name;
    const mode = normalizeMode(folderSpec.mode);
    const flags = modeFlags(mode);
    const cachedId = store.getFolderIdByName(folderTargetName);
    const cachedKey = cachedId ? `douyin:${cachedId}` : `douyin:name:${folderTargetName}`;
    const cachedState = cachedId ? store.getFolderState(cachedKey) : {};
    const initialized = Boolean(cachedState.initialized);
    const nowIso = new Date(nowFn()).toISOString();

    let res = await listFn({
      folderName: folderTargetName,
      folderId: initialized ? cachedId : '',
      pageLimit: initialized ? cfg.pageLimit : cfg.baselinePageLimit,
    });

    if (!res.ok && res.reason === 'FOLDER_NOT_FOUND' && initialized && cachedId) {
      log.warn(`抖音收藏夹缓存 ID 失效（${cachedId}），改按名称「${folderTargetName}」重新查找`);
      store.setFolderIdByName(folderTargetName, '');
      res = await listFn({
        folderName: folderTargetName,
        folderId: '',
        pageLimit: cfg.baselinePageLimit,
      });
    }

    if (!res.ok) {
      const reason = res.reason || 'DL_FAIL';
      log.warn(`抖音收藏夹「${folderTargetName}」拉取失败（${reason}）：${String(res.detail || '').slice(0, 200)}`);
      store.updateFolderState(cachedKey, { name: folderTargetName, mode, lastPollAt: nowIso, lastError: reason });

      if (reason === 'NEED_COOKIE' || reason === 'COOKIE_EXPIRED' || reason === 'COOKIE_MISSING') {
        await maybeAlert({
          cfg,
          folderKey: cachedKey,
          reason,
          message: `抖音收藏夹「${folderTargetName}」自动检查检测到 cookie 失效了，请重新导出更新后再恢复自动同步。`,
          replyTo,
        });
        return {
          ok: false,
          stopAll: true,
          reason,
          summary: `检查「${folderTargetName}」失败：抖音 cookie 已失效，请重新导出更新。`,
        };
      }
      if (reason === 'FOLDER_NOT_FOUND') {
        await maybeAlert({
          cfg,
          folderKey: cachedKey,
          reason,
          message: `抖音里找不到名为「${folderTargetName}」的收藏夹，请确认名称是否一致。`,
          replyTo,
        });
        return {
          ok: false,
          reason,
          summary: `未找到名为「${folderTargetName}」的抖音收藏夹。`,
        };
      }
      return {
        ok: false,
        reason,
        summary: `检查「${folderTargetName}」失败（${reason}），稍后会自动重试。`,
      };
    }

    const folder = res.folder || {};
    const folderId = String(folder.collects_id || cachedId || '');
    const folderName = String(folder.name || folderTargetName);
    const folderKey = folderId ? `douyin:${folderId}` : cachedKey;
    if (folderId) store.setFolderIdByName(folderTargetName, folderId);

    const items = Array.isArray(res.items) ? res.items : [];
    const curState = store.getFolderState(folderKey);

    if (!curState.initialized) {
      let marked = 0;
      for (const it of items) {
        const aid = String((it && it.aweme_id) || '').trim();
        if (!aid) continue;
        const vKey = `douyin:${aid}`;
        if (!store.isVideoHandled(vKey)) {
          store.markVideoHandled(vKey, {
            source: 'baseline',
            at: nowIso,
            title: it.desc || '',
          });
        }
        marked++;
      }
      store.updateFolderState(folderKey, {
        initialized: true,
        name: folderName,
        mode,
        baselineCount: marked,
        lastPollAt: nowIso,
        lastError: '',
        lastAlertAt: '',
        lastAlertReason: '',
      });
      log.info(`抖音收藏夹「${folderName}」（${flags.label}）首次基线完成：已记录 ${marked} 条历史作品，不执行处理`);
      return {
        ok: true,
        baseline: true,
        baselineCount: marked,
        folder: { collects_id: folderId, name: folderName, mode },
        summary: `首次建立「${folderName}」（${flags.label}）基线：已记录 ${marked} 条已有内容（不处理）。之后新收藏的视频会自动同步。`,
      };
    }

    store.updateFolderState(folderKey, {
      name: folderName,
      mode,
      lastPollAt: nowIso,
      lastError: '',
      lastAlertAt: '',
      lastAlertReason: '',
    });

    const pending = [];
    for (const it of items) {
      const aid = String((it && it.aweme_id) || '').trim();
      if (!aid) continue;
      const vKey = `douyin:${aid}`;
      if (store.isVideoHandled(vKey)) continue;
      if (inFlightSet.has(vKey)) continue;
      if (store.getRetryCount(vKey) >= MAX_RETRY) continue;
      pending.push(it);
    }

    if (!pending.length) {
      log.info(`抖音收藏夹「${folderName}」（${flags.label}）检查完成：暂无新增（列表 ${items.length} 条）`);
      return {
        ok: true,
        processed: 0,
        skipped: 0,
        failed: 0,
        summary: `已检查「${folderName}」：暂无新增（基线 ${curState.baselineCount || 0} 条）。`,
      };
    }

    const batch = pending.slice().reverse().slice(0, Math.max(0, remainingBudget));
    let processed = 0;
    let skipped = 0;
    let failed = 0;
    let pausedForManual = false;
    let stopAll = false;

    for (const it of batch) {
      if (trigger === 'timer' && isManualBusyFn()) {
        log.info('抖音收藏夹轮询：手动转写介入，暂停本轮剩余条目');
        pausedForManual = true;
        break;
      }
      const aid = String(it.aweme_id).trim();
      const vKey = `douyin:${aid}`;
      if (!it.is_video) {
        store.markVideoHandled(vKey, {
          source: 'skipped',
          at: new Date(nowFn()).toISOString(),
          title: it.desc || '图文笔记',
        });
        skipped++;
        log.info(`抖音收藏夹「${folderName}」跳过非视频作品：${aid}`);
        continue;
      }

      const url = it.url || `https://www.douyin.com/video/${aid}`;
      log.info(`抖音收藏夹「${folderName}」（${flags.label}）发现新视频：${aid} ${String(it.desc || '').slice(0, 40)}`);
      inFlightSet.add(vKey);
      let result;
      try {
        result = await handleVideoFn({
          url,
          platform: douyinPlatform,
          keepVideo: flags.keepVideo,
          transcribe: flags.transcribe,
        });
      } catch (e) {
        log.err(`抖音收藏夹处理抛异常：${aid}`, e);
        result = { ok: false, reason: 'ERROR', detail: String((e && e.message) || e) };
      } finally {
        inFlightSet.delete(vKey);
      }

      if (result && result.ok) {
        store.markVideoHandled(vKey, {
          source: 'favorites',
          at: new Date(nowFn()).toISOString(),
          file: result.file || '',
          title: result.title || it.desc || '',
        });
        store.clearRetry(vKey);
        processed++;
        if (cfg.notifyOnSuccess && result.brief) {
          const target = await resolveTarget(replyTo);
          if (target) {
            const card = buildCard({ ...result.brief, origin: `${result.brief.origin || '抖音'} · ${folderName}` });
            await notifyCardFn(target, card);
          } else {
            log.warn(`抖音收藏夹处理已完成，但未找到飞书通知目标：${aid}`);
          }
        }
        continue;
      }

      const reason = (result && result.reason) || 'DL_FAIL';
      if (reason === 'NO_VIDEO') {
        store.markVideoHandled(vKey, {
          source: 'skipped',
          at: new Date(nowFn()).toISOString(),
          title: it.desc || '',
        });
        skipped++;
        continue;
      }
      if (reason === 'COOKIE_MISSING' || reason === 'COOKIE_EXPIRED' || reason === 'NEED_COOKIE') {
        failed++;
        stopAll = true;
        await maybeAlert({
          cfg,
          folderKey,
          reason,
          message: `抖音收藏夹「${folderName}」下载新视频时 cookie 失效了，已暂停本轮，请重新导出更新。`,
          replyTo,
        });
        break;
      }

      failed++;
      const retry = store.bumpRetry(vKey, reason);
      log.warn(`抖音收藏夹视频处理失败（第 ${retry.count}/${MAX_RETRY} 次）：${aid} reason=${reason}`);
      if (retry.count >= MAX_RETRY && cfg.notifyOnError) {
        const target = await resolveTarget(replyTo);
        if (target) {
          await notifyTextFn(target, `抖音收藏夹「${folderName}」有一条视频连续失败 ${retry.count} 次，已跳过自动重试：${url}`);
        }
      }
    }

    const parts = [];
    if (processed) parts.push(`处理 ${processed} 条（${flags.label}）`);
    if (skipped) parts.push(`跳过 ${skipped} 条图文/无视频`);
    if (failed) parts.push(`失败 ${failed} 条`);
    if (pausedForManual) parts.push('因手动任务让步提前结束');
    return {
      ok: true,
      processed,
      skipped,
      failed,
      pausedForManual,
      stopAll,
      summary: `已检查「${folderName}」：${parts.join('，') || '无变化'}。`,
    };
  }

  async function runOnce({ trigger = 'timer', replyTo = null } = {}) {
    const rawCfg = getConfig();
    const folders = Array.isArray(rawCfg.folders) && rawCfg.folders.length
      ? rawCfg.folders
      : normalizeFolders(rawCfg);
    const cfg = { ...rawCfg, folders };

    if (!cfg.enabled && trigger === 'timer') {
      return { ok: true, skipped: true, reason: 'DISABLED' };
    }
    if (!cfg.folders.length) {
      return { ok: false, reason: 'NO_FOLDER', summary: '未配置要监听的抖音收藏夹名称。' };
    }
    if (running) {
      return { ok: true, busy: true, summary: '抖音收藏夹正在检查中，稍后再试。' };
    }
    if (trigger === 'timer' && isManualBusyFn()) {
      log.info('抖音收藏夹轮询：检测到飞书手动转写进行中，本轮让步跳过');
      return { ok: true, skipped: true, reason: 'MANUAL_BUSY' };
    }

    running = true;
    try {
      if (cfg.folders.length === 1) {
        return await runSingleFolder({
          cfg,
          folderSpec: cfg.folders[0],
          trigger,
          replyTo,
          remainingBudget: cfg.maxPerRound,
        });
      }

      let budget = cfg.maxPerRound;
      let totalProcessed = 0;
      let totalSkipped = 0;
      let totalFailed = 0;
      let anyBaseline = false;
      const summaries = [];

      for (const folderSpec of cfg.folders) {
        if (budget <= 0) break;
        const r = await runSingleFolder({
          cfg,
          folderSpec,
          trigger,
          replyTo,
          remainingBudget: budget,
        });
        if (r.summary) summaries.push(r.summary);
        if (r.baseline) anyBaseline = true;
        totalProcessed += Number(r.processed || 0);
        totalSkipped += Number(r.skipped || 0);
        totalFailed += Number(r.failed || 0);
        budget = Math.max(0, budget - Number(r.processed || 0));
        if (r.stopAll || r.pausedForManual) break;
      }

      return {
        ok: true,
        baseline: anyBaseline && totalProcessed === 0 && totalFailed === 0,
        processed: totalProcessed,
        skipped: totalSkipped,
        failed: totalFailed,
        summary: summaries.join('\n'),
      };
    } finally {
      running = false;
    }
  }

  function clearTimers() {
    if (initTimer) {
      clearTimeout(initTimer);
      initTimer = null;
    }
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    currentIntervalMs = 0;
  }

  function reschedule() {
    const cfg = getConfig();
    if (!cfg.enabled) {
      if (timer || initTimer) {
        clearTimers();
        log.info('抖音收藏夹轮询：已关闭');
      }
      return;
    }
    const intervalMs = cfg.pollMinutes * 60 * 1000;
    if (timer && currentIntervalMs === intervalMs) return;
    clearTimers();
    currentIntervalMs = intervalMs;
    timer = setInterval(() => {
      runOnce({ trigger: 'timer' }).catch((e) => log.err('抖音收藏夹定时任务异常（已兜住）', e));
    }, intervalMs);
    if (timer.unref) timer.unref();
    const names = (cfg.folders || []).map((f) => `${f.name}(${modeFlags(f.mode).label})`).join('、');
    log.info(`抖音收藏夹轮询：已开启（${names}，每 ${cfg.pollMinutes} 分钟）`);
  }

  function start() {
    reschedule();
    const cfg = getConfig();
    if (cfg.enabled) {
      initTimer = setTimeout(() => {
        initTimer = null;
        runOnce({ trigger: 'timer' }).catch((e) => log.err('抖音收藏夹启动首次检查异常（已兜住）', e));
      }, INITIAL_DELAY_MS);
      if (initTimer.unref) initTimer.unref();
    }
    if (typeof configModule.onReload === 'function') {
      configModule.onReload(() => reschedule());
    }
  }

  function stop() {
    clearTimers();
  }

  function statusLine() {
    const cfg = getConfig();
    if (!cfg.enabled) return '抖音收藏夹：关';
    const folders = cfg.folders || [];
    const parts = folders.map((f) => {
      const fid = store.getFolderIdByName(f.name);
      const fState = fid ? store.getFolderState(`douyin:${fid}`) : store.getFolderState(`douyin:name:${f.name}`);
      const baseText = fState.initialized ? `基线 ${fState.baselineCount || 0}` : '待建基线';
      const errText = fState.lastError ? ` 异常:${fState.lastError}` : '';
      return `「${f.name}」[${modeFlags(f.mode).label}｜${baseText}｜${formatClock(fState.lastPollAt)}${errText}]`;
    });
    return `抖音收藏夹：开（每 ${cfg.pollMinutes} 分钟，${parts.join('，')}）`;
  }

  return { runOnce, start, stop, reschedule, statusLine };
}

module.exports = {
  createDouyinFavoritesWatcher,
  readFavConfig,
  normalizeFolders,
  normalizeMode,
  modeFlags,
  defaultListFavorites,
  MAX_RETRY,
};
