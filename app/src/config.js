const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const ENV_FILE = path.join(ROOT, '.env');
const CONFIG_FILE = path.join(ROOT, 'config.json');
const CONFIG_EXAMPLE = path.join(ROOT, 'config.example.json');

function parseEnv(file) {
  if (!fs.existsSync(file)) return {};
  let text;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch (e) {
    console.error(`[config] 读不到 ${file}（${e.code}），本次忽略，改用环境变量。`);
    return {};
  }
  const out = {};
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq < 0) continue;
    out[line.slice(0, eq).trim()] = line.slice(eq + 1).trim();
  }
  return out;
}

const env = { ...parseEnv(ENV_FILE), ...process.env };

// 本机直接 npm start 时没有 docker 的 env_file，把 .env 里剩下的键补进 process.env
for (const [k, v] of Object.entries(parseEnv(ENV_FILE))) {
  if (process.env[k] == null) process.env[k] = v;
}

const settings = {
  appId: env.FEISHU_APP_ID || '',
  appSecret: env.FEISHU_APP_SECRET || '',
  llmKey: env.LLM_API_KEY || '',
  asrKey: env.ASR_API_KEY || env.DASHSCOPE_API_KEY || '',
  inboxDir: env.INBOX_DIR || '/data/00_收件箱',
  douyinCookies: env.DOUYIN_COOKIES || '',
  bilibiliCookies: env.BILIBILI_COOKIES || '',
  stateDir: env.STATE_DIR || path.join(ROOT, 'state'),
  healthPort: Number(env.HEALTH_PORT || 8080),
};

let config = readConfig();

function readConfig() {
  const file = fs.existsSync(CONFIG_FILE) ? CONFIG_FILE : CONFIG_EXAMPLE;
  try {
    if (fs.statSync(file).isDirectory()) {
      throw new Error(
        `这是个目录，不是文件。多半是宿主上缺 config.json，被 docker 挂载时自动建成了目录。\n` +
          `在项目根目录执行：rmdir config.json && cp config.example.json config.json`
      );
    }
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    throw new Error(`config 读取失败（${file}）：${e.message}`);
  }
}

const reloadListeners = [];

function onReload(fn) {
  if (typeof fn === 'function') reloadListeners.push(fn);
}

function watch() {
  if (!config.hotreload || !fs.existsSync(CONFIG_FILE)) return;
  let timer = null;
  fs.watch(CONFIG_FILE, () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      try {
        config = readConfig();
        require('./shared/log').info('config.json 已热重载');
        for (const fn of reloadListeners) {
          try {
            fn(config);
          } catch (e) {
            require('./shared/log').err('热重载监听回调失败', e);
          }
        }
      } catch (e) {
        require('./shared/log').err('热重载失败，继续用旧配置', e);
      }
    }, 500);
  });
}

function assertReady() {
  const missing = [];
  if (!settings.appId) missing.push('FEISHU_APP_ID');
  if (!settings.appSecret) missing.push('FEISHU_APP_SECRET');
  if (missing.length) {
    throw new Error(`缺少必需的环境变量：${missing.join('、')}。请复制 .env.example 为 .env 并填写。`);
  }
  const warn = [];
  if (!settings.llmKey) {
    warn.push('LLM_API_KEY（可选：未配置时将跳过大模型排版，直接输出原始转写 Markdown）');
  }
  const mode = String(config.asr_mode || 'cloud').toLowerCase();
  if (mode !== 'local' && !settings.asrKey) {
    warn.push('ASR_API_KEY / DASHSCOPE_API_KEY（云端语音/视频转写会不可用）');
  }
  if (warn.length) {
    require('./shared/log').warn(`提示：${warn.join('；')}`);
  }
}

module.exports = {
  settings,
  get config() {
    return config;
  },
  watch,
  onReload,
  assertReady,
};
