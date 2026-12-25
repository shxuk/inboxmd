const http = require('http');
const path = require('path');
const Lark = require('@larksuiteoapi/node-sdk');

const configModule = require('./config');
const { settings } = configModule;
const log = require('./shared/log');
const feishu = require('./ports/feishu');
const store = require('./store/disk');
const asr = require('./shared/asr');
const tmp = require('./shared/tmp');
const { resolveRecipient, sessionKey } = require('./ports/recipient');
const { buildCard } = require('./ports/card');
const { extractUrls, detectPlatform } = require('./router/platforms');
const { parseContent } = require('./ports/content');
const { handleMessage } = require('./router');
const { handleVideo } = require('./handlers/video');
const number = require('./store/number');
const stateStore = require('./store/state');
const { createDouyinFavoritesWatcher } = require('./watchers/douyinFavorites');
const { HELP, receiptFor, FAIL_DEFAULT, FAIL_BUSY } = require('./ports/copy');

const busy = new Set();
const inFlightVideos = new Set();
let manualBusyCount = 0;

const favoritesWatcher = createDouyinFavoritesWatcher({
  stateStore,
  inFlightSet: inFlightVideos,
  isManualBusyFn: () => manualBusyCount > 0,
});

function ackFor(recipient, label) {
  return (code) => feishu.replyText(recipient, `收到${label}【${code}】，转写后存盘，并发送md卡片。`);
}

function statusText() {
  const cfg = configModule.config;
  const on = (v) => (v ? '开' : '关');
  return [
    `收件箱：${store.reachable() ? '可写' : '写不进去！'}`,
    `AI 整理：${on(cfg.ai_enabled !== false && Boolean(settings.llmKey))} ｜ 图片识别：${on(cfg.ocr_enabled)} ｜ 语音转写：${on(cfg.asr_enabled)}`,
    `正文排版：${on(cfg.format_enabled !== false && Boolean(settings.llmKey))}`,
    `转写模式：${asr.asrMode()}（本地服务：${asr.localUrl()}）`,
    `保留原视频：${on(cfg.keep_video !== false)} ｜ 关键帧：${on(cfg.frame_extract_enabled !== false)}`,
    `今天已收：${store.todayCount()} 篇`,
    favoritesWatcher.statusLine(),
    `运行时长：${Math.round((Date.now() - startedAt) / 60000)} 分钟`,
  ].join('\n');
}

async function sendReceipt(recipient, result) {
  if (result && result.brief) {
    await feishu.replyCard(recipient, buildCard(result.brief));
    return;
  }

  if (result && result.receipt) {
    return void (await feishu.replyText(recipient, result.receipt));
  }
}

async function handleLink({ recipient, messageId, url, platform, onCode }) {
  let result;
  manualBusyCount += 1;
  try {
    result = await handleVideo({ url, platform, onCode });
  } catch (e) {
    log.err('视频处理抛了异常（已兜住）', e);
    result = { ok: false, reason: 'ERROR', detail: String((e && e.message) || e) };
  } finally {
    manualBusyCount = Math.max(0, manualBusyCount - 1);
  }
  if (result.ok) {
    if (result.videoId) {
      const pKey = result.platformKey || (platform && platform.key) || 'douyin';
      stateStore.markVideoHandled(`${pKey}:${result.videoId}`, {
        source: 'manual',
        file: result.file || '',
        title: result.title || '',
      });
    }
    await sendReceipt(recipient, result);
  } else {
    if (['DL_NET', 'DL_TIMEOUT', 'DL_FAIL', 'ASR_FAIL'].includes(result.reason)) store.forget(messageId);
    await feishu.replyText(recipient, receiptFor(result));
  }
}

function dedupKey(data, msg) {
  return (msg && msg.message_id) || (data && data.event_id) || '';
}

async function onMessage(data) {
  const msg = (data && (data.message || (data.event && data.event.message))) || {};
  const messageId = dedupKey(data, msg);
  const messageType = msg.message_type || '';

  const recipient = resolveRecipient(data, msg);
  if (recipient) stateStore.setRecipient(recipient);

  log.info(
    `收到消息：type=${messageType}${messageId ? ` id=…${messageId.slice(-6)}` : ''}` +
      ` 回给=${recipient ? recipient.idType : '拿不到目标'}`
  );

  if (store.alreadyHandled(messageId)) {
    log.info(`去重跳过：id=…${messageId.slice(-6)}`);
    return;
  }

  if (messageType === 'text') {
    const text = parseContent(messageType, msg.content || '').text;
    const trimmed = text.trim();
    if (trimmed === '帮助' || trimmed === 'help') return void (await feishu.replyText(recipient, HELP));

    if (trimmed === '状态' || trimmed === 'status') return void (await feishu.replyText(recipient, statusText()));

    if (trimmed === '同步收藏' || trimmed === '检查收藏') {
      const res = await favoritesWatcher.runOnce({ trigger: 'manual', replyTo: recipient });
      return void (await feishu.replyText(recipient, res.summary || '已触发收藏夹检查。'));
    }

    const urls = extractUrls(text);
    const platform = urls.map(detectPlatform).find(Boolean);
    if (platform) {
      const url = urls.find((u) => platform.detect(u));
      const sk = sessionKey(data, msg);
      if (sk && busy.has(sk)) return void (await feishu.replyText(recipient, FAIL_BUSY));
      if (sk) busy.add(sk);
      try {
        await handleLink({ recipient, messageId, url, platform, onCode: ackFor(recipient, '链接') });
      } finally {
        if (sk) busy.delete(sk);
      }
      return;
    }
  }

  const sk = messageType === 'audio' ? sessionKey(data, msg) : '';
  if (sk && busy.has(sk)) return void (await feishu.replyText(recipient, FAIL_BUSY));
  if (sk) busy.add(sk);
  try {
    const result = await handleMessage({
      messageId,
      messageType,
      contentJson: msg.content || '',
      onCode: messageType === 'audio' ? ackFor(recipient, '语音') : undefined,
    });
    if (!result.ok && result.retryable) store.forget(messageId);
    await sendReceipt(recipient, result);
  } finally {
    if (sk) busy.delete(sk);
  }
}

const startedAt = Date.now();

async function onCardAction(data) {
  try {
    const value = (data && data.action && data.action.value) || {};
    if (value.t !== 'full' || !value.f) return { toast: { type: 'info', content: '这个按钮不认识' } };
    const ctx = (data && data.context) || {};
    const chatId = ctx.open_chat_id || data.open_chat_id || '';
    if (!chatId) return { toast: { type: 'error', content: '拿不到会话，发不出去' } };
    if (!stateStore.getRecipient()) {
      stateStore.setRecipient({ idType: 'chat_id', id: chatId });
    }
    const full = path.join(settings.inboxDir, String(value.f));
    const ok = await feishu.sendMdFile({ idType: 'chat_id', id: chatId }, full);
    return ok
      ? { toast: { type: 'info', content: '全文已发送' } }
      : { toast: { type: 'error', content: '文件没发出去，详情已记日志' } };
  } catch (e) {
    log.err('卡片回调处理失败', e);
    return { toast: { type: 'error', content: '出错了，详情已记日志' } };
  }
}

function main() {
  configModule.assertReady();
  log.info('inboxmd 启动');
  log.info(`收件箱：${settings.inboxDir}（${store.reachable() ? '可写' : '不可写！'}）`);

  log.info(`日志清理：删掉 ${log.cleanup()} 个超期文件（保留 ${log.RETAIN_DAYS} 天）`);
  setInterval(() => log.cleanup(), 24 * 60 * 60 * 1000).unref();

  const swept = tmp.sweepStale();
  log.info(
    `临时目录清洗：删掉 ${swept.dirs} 个目录、${swept.files} 个文件` +
      `（约 ${Math.round(swept.bytes / 1048576)} MB）`
  );

  const idx = number.init();
  log.info(`编号索引：扫描到 ${idx.count} 条，当前最大编号 ${idx.max || '（无）'}`);

  (async () => {
    const ff = await asr.hasFfmpeg();
    log.mark(
      'SELFTEST.log',
      `收件箱=${store.reachable() ? '可写' : '不可写'} ｜ ffmpeg=${ff ? '有' : '没有（语音/视频转写不可用）'}`
    );
  })();

  configModule.watch();
  favoritesWatcher.start();

  http
    .createServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('ok\n');
    })
    .listen(settings.healthPort, () => log.info(`健康检查：http://127.0.0.1:${settings.healthPort}/`));

  const wsClient = new Lark.WSClient({
    appId: settings.appId,
    appSecret: settings.appSecret,
    loggerLevel: Lark.LoggerLevel.info,
  });

  wsClient.start({
    eventDispatcher: new Lark.EventDispatcher({}).register({
      'im.message.receive_v1': async (data) => {
        try {
          await onMessage(data);
        } catch (e) {
          log.err('处理消息时崩了（已兜住，不影响下一条）', e);
          const msg = (data && (data.message || (data.event && data.event.message))) || {};
          store.forget(dedupKey(data, msg));
          try {
            const recipient = resolveRecipient(data, msg);
            if (recipient) await feishu.replyText(recipient, FAIL_DEFAULT);
          } catch {
            void 0;
          }
        }
      },
      'card.action.trigger': onCardAction,
    }),
  });

  log.info('已连上飞书，等你丢东西进来。');
}

module.exports = { HELP, statusText, receiptFor, onMessage, main };
