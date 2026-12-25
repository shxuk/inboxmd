const fs = require('fs');
const path = require('path');
const Lark = require('@larksuiteoapi/node-sdk');

const { settings } = require('../config');
const log = require('../shared/log');

const client = new Lark.Client({ appId: settings.appId, appSecret: settings.appSecret });

async function replyText(to, text) {
  if (!to || !to.id) {
    log.err('回执发送失败：拿不到回复目标（这条事件里既没有 sender.open_id 也没有 chat_id）');
    return false;
  }
  try {
    await client.im.message.create({
      params: { receive_id_type: to.idType },
      data: {
        receive_id: to.id,
        msg_type: 'text',
        content: JSON.stringify({ text }),
      },
    });
    return true;
  } catch (e) {
    log.err('回执发送失败', e);
    return false;
  }
}

async function replyCard(to, card) {
  if (!to || !to.id) {
    log.err('卡片发送失败：拿不到回复目标');
    return false;
  }
  try {
    await client.im.message.create({
      params: { receive_id_type: to.idType },
      data: {
        receive_id: to.id,
        msg_type: 'interactive',
        content: JSON.stringify(card),
      },
    });
    return true;
  } catch (e) {
    log.err('卡片发送失败（调用方会退回纯文本）', e);
    return false;
  }
}

let tokenCache = { value: '', expireAt: 0 };

async function tenantToken() {
  if (tokenCache.value && Date.now() < tokenCache.expireAt) return tokenCache.value;
  const res = await fetch('https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify({ app_id: settings.appId, app_secret: settings.appSecret }),
  });
  const data = await res.json();
  if (data.code !== 0) throw new Error(`token_fail_${data.code}_${data.msg || ''}`);
  const ttl = Math.max(60, Number(data.expire || 7200) - 300);
  tokenCache = { value: data.tenant_access_token, expireAt: Date.now() + ttl * 1000 };
  return tokenCache.value;
}

async function sendMdFile(to, mdPath) {
  if (!to || !to.id) {
    log.err('md 附件发送失败：拿不到回复目标');
    return false;
  }
  if (typeof fetch !== 'function' || typeof FormData !== 'function' || typeof Blob !== 'function') {
    log.err('md 附件发送失败：运行时缺 fetch / FormData / Blob');
    return false;
  }
  try {
    const md = fs.readFileSync(mdPath, 'utf8');
    const name = path.basename(mdPath);
    const token = await tenantToken();

    const form = new FormData();
    form.append('file_type', 'stream');
    form.append('file_name', name);
    form.append('file', new Blob([md], { type: 'text/markdown' }), name);

    const up = await fetch('https://open.feishu.cn/open-apis/im/v1/files', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    });
    const upData = await up.json();
    if (upData.code !== 0) throw new Error(`upload_fail_${upData.code}_${(upData.msg || '').slice(0, 80)}`);
    const fileKey = upData.data && upData.data.file_key;
    if (!fileKey) throw new Error('upload_no_file_key');

    const sent = await fetch(`https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=${to.idType}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json; charset=utf-8', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ receive_id: to.id, msg_type: 'file', content: JSON.stringify({ file_key: fileKey }) }),
    });
    const sentData = await sent.json();
    if (sentData.code !== 0) throw new Error(`send_fail_${sentData.code}_${(sentData.msg || '').slice(0, 80)}`);

    log.info(`md 附件已发送：${name}`);
    return true;
  } catch (e) {
    log.err('md 附件发送失败', e);
    return false;
  }
}

async function downloadResource({ messageId, fileKey, kind, destPath }) {
  if (!messageId || !fileKey) {
    throw new Error(`缺少必要参数：message_id=${messageId || '空'} file_key=${fileKey || '空'}`);
  }

  const res = await client.im.messageResource.get({
    path: { message_id: messageId, file_key: fileKey },
    params: { type: kind === 'image' ? 'image' : 'file' },
  });

  fs.mkdirSync(path.dirname(destPath), { recursive: true });
  await res.writeFile(destPath);
  const headers = (res && res.headers) || {};
  const contentType = headers['content-type'] || headers['Content-Type'] || '';
  return { destPath, contentType };
}

async function discoverDefaultRecipient() {
  try {
    const token = await tenantToken();
    const res = await fetch('https://open.feishu.cn/open-apis/im/v1/chats?page_size=20', {
      headers: { Authorization: `Bearer ${token}` },
    });
    const data = await res.json();
    if (data.code !== 0) {
      log.warn(`发现飞书默认通知群失败：code=${data.code} msg=${data.msg || ''}`);
      return null;
    }
    const items = (data.data && Array.isArray(data.data.items) && data.data.items) || [];
    if (!items.length) return null;
    const preferred = items.find((c) => c && c.chat_id && /知识库/.test(String(c.name || ''))) || items.find((c) => c && c.chat_id);
    return preferred ? { idType: 'chat_id', id: String(preferred.chat_id) } : null;
  } catch (e) {
    log.warn(`发现飞书默认通知群异常：${String(e.message || e).slice(0, 120)}`);
    return null;
  }
}

module.exports = { replyText, replyCard, sendMdFile, tenantToken, downloadResource, discoverDefaultRecipient };
