const fs = require('fs');
const path = require('path');

const { settings } = require('../config');
const log = require('../shared/log');

const MAX_HANDLED = 10000;
const STATE_VERSION = 1;

function emptyState() {
  return {
    version: STATE_VERSION,
    lastRecipient: null,
    folderIdsByName: {},
    folders: {},
    handledVideos: {},
    retries: {},
  };
}

function stateFile() {
  return path.join(settings.stateDir, 'state.json');
}

let cache = null;
let loadedPath = '';

function normalize(raw) {
  const base = emptyState();
  if (!raw || typeof raw !== 'object') return base;
  base.lastRecipient =
    raw.lastRecipient && raw.lastRecipient.id && raw.lastRecipient.idType
      ? { idType: String(raw.lastRecipient.idType), id: String(raw.lastRecipient.id) }
      : null;
  base.folderIdsByName = raw.folderIdsByName && typeof raw.folderIdsByName === 'object' ? { ...raw.folderIdsByName } : {};
  base.folders = raw.folders && typeof raw.folders === 'object' ? { ...raw.folders } : {};
  base.handledVideos = raw.handledVideos && typeof raw.handledVideos === 'object' ? { ...raw.handledVideos } : {};
  base.retries = raw.retries && typeof raw.retries === 'object' ? { ...raw.retries } : {};
  return base;
}

function load() {
  const file = stateFile();
  if (cache && loadedPath === file) return cache;
  loadedPath = file;
  if (!fs.existsSync(file)) {
    cache = emptyState();
    return cache;
  }
  try {
    const raw = JSON.parse(fs.readFileSync(file, 'utf8'));
    cache = normalize(raw);
  } catch (e) {
    log.warn(`状态文件读取失败，已按空状态重新初始化（${file}）：${String(e.message || e).slice(0, 120)}`);
    cache = emptyState();
  }
  return cache;
}

function trimHandled(st) {
  const keys = Object.keys(st.handledVideos);
  if (keys.length <= MAX_HANDLED) return;
  // 优先淘汰最旧的 skipped / manual，尽量保留 baseline / favorites，避免老收藏被重新拉取
  const rank = (rec) => {
    const src = (rec && rec.source) || '';
    if (src === 'skipped') return 0;
    if (src === 'manual') return 1;
    return 2;
  };
  keys.sort((a, b) => {
    const ra = rank(st.handledVideos[a]);
    const rb = rank(st.handledVideos[b]);
    if (ra !== rb) return ra - rb;
    const ta = String((st.handledVideos[a] && st.handledVideos[a].at) || '');
    const tb = String((st.handledVideos[b] && st.handledVideos[b].at) || '');
    return ta.localeCompare(tb);
  });
  const dropCount = keys.length - MAX_HANDLED;
  for (let i = 0; i < dropCount; i++) {
    delete st.handledVideos[keys[i]];
  }
}

function save(st) {
  trimHandled(st);
  const file = stateFile();
  const dir = path.dirname(file);
  const tmpFile = `${file}.tmp`;
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(tmpFile, JSON.stringify(st, null, 2) + '\n', 'utf8');
  fs.renameSync(tmpFile, file);
}

function resetCache() {
  cache = null;
  loadedPath = '';
}

function getRecipient() {
  const st = load();
  return st.lastRecipient ? { ...st.lastRecipient } : null;
}

function setRecipient(recipient) {
  if (!recipient || !recipient.id || !recipient.idType) return false;
  const st = load();
  const next = { idType: String(recipient.idType), id: String(recipient.id) };
  if (st.lastRecipient && st.lastRecipient.idType === next.idType && st.lastRecipient.id === next.id) {
    return false;
  }
  st.lastRecipient = next;
  save(st);
  return true;
}

function getVideoRecord(videoKey) {
  if (!videoKey) return null;
  const st = load();
  const rec = st.handledVideos[videoKey];
  return rec ? { ...rec } : null;
}

function isVideoHandled(videoKey) {
  return Boolean(getVideoRecord(videoKey));
}

function markVideoHandled(videoKey, meta = {}) {
  if (!videoKey) return null;
  const st = load();
  const rec = {
    source: String(meta.source || 'manual'),
    at: meta.at || new Date().toISOString(),
    file: meta.file ? String(meta.file) : '',
    title: meta.title ? String(meta.title).slice(0, 120) : '',
  };
  st.handledVideos[videoKey] = rec;
  save(st);
  return rec;
}

function getRetryCount(videoKey) {
  if (!videoKey) return 0;
  const st = load();
  const rec = st.retries[videoKey];
  return rec && Number.isFinite(Number(rec.count)) ? Number(rec.count) : 0;
}

function bumpRetry(videoKey, reason = '') {
  if (!videoKey) return { count: 0, reason: '' };
  const st = load();
  const prev = st.retries[videoKey] || { count: 0 };
  const next = {
    count: Number(prev.count || 0) + 1,
    reason: String(reason || ''),
    lastAt: new Date().toISOString(),
  };
  st.retries[videoKey] = next;
  save(st);
  return next;
}

function clearRetry(videoKey) {
  if (!videoKey) return;
  const st = load();
  if (st.retries[videoKey]) {
    delete st.retries[videoKey];
    save(st);
  }
}

function getFolderIdByName(name) {
  const key = String(name || '').trim();
  if (!key) return '';
  const st = load();
  return String(st.folderIdsByName[key] || '');
}

function setFolderIdByName(name, id) {
  const key = String(name || '').trim();
  if (!key) return;
  const st = load();
  if (id) {
    st.folderIdsByName[key] = String(id);
  } else {
    delete st.folderIdsByName[key];
  }
  save(st);
}

function getFolderState(folderKey) {
  if (!folderKey) return {};
  const st = load();
  return st.folders[folderKey] ? { ...st.folders[folderKey] } : {};
}

function updateFolderState(folderKey, patch = {}) {
  if (!folderKey) return {};
  const st = load();
  const prev = st.folders[folderKey] && typeof st.folders[folderKey] === 'object' ? st.folders[folderKey] : {};
  const next = { ...prev, ...patch };
  st.folders[folderKey] = next;
  save(st);
  return { ...next };
}

function getAll() {
  const st = load();
  return {
    version: st.version,
    lastRecipient: st.lastRecipient ? { ...st.lastRecipient } : null,
    folderIdsByName: { ...st.folderIdsByName },
    folders: { ...st.folders },
    handledVideos: { ...st.handledVideos },
    retries: { ...st.retries },
  };
}

module.exports = {
  stateFile,
  resetCache,
  getRecipient,
  setRecipient,
  isVideoHandled,
  getVideoRecord,
  markVideoHandled,
  getRetryCount,
  bumpRetry,
  clearRetry,
  getFolderIdByName,
  setFolderIdByName,
  getFolderState,
  updateFolderState,
  getAll,
};
