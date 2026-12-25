

function resolveRecipient(data, msg) {
  const senderOpenId = (data && data.sender && data.sender.sender_id && data.sender.sender_id.open_id) || '';
  const chatType = (msg && msg.chat_type) || '';
  const chatId = (msg && msg.chat_id) || '';

  if (chatType === 'group' && chatId) return { idType: 'chat_id', id: chatId };
  if (senderOpenId) return { idType: 'open_id', id: senderOpenId };
  if (chatId) return { idType: 'chat_id', id: chatId }; 
  return null;
}

function sessionKey(data, msg) {
  const r = resolveRecipient(data, msg);
  return r ? `${r.idType}:${r.id}` : null;
}

module.exports = { resolveRecipient, sessionKey };
