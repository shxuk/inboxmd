const MAX_POINTS = 5;

function takePoints(points) {
  return Array.isArray(points) ? points.filter(Boolean).slice(0, MAX_POINTS) : [];
}

function buildCard(b = {}) {
  const elements = [];

  const info = [
    b.origin && `**来源**：${b.origin}`,
    b.channel && `**博主**：${b.channel}`,
    b.duration && `**时长**：${b.duration}`,
  ]
    .filter(Boolean)
    .join(' ｜ ');
  if (info) {
    elements.push({ tag: 'div', text: { tag: 'lark_md', content: info } });
  }

  if (b.summary) {
    elements.push({ tag: 'div', text: { tag: 'lark_md', content: `**📌 摘要**：${b.summary}` } });
  }

  const points = takePoints(b.points);
  if (points.length) {
    elements.push({
      tag: 'div',
      text: { tag: 'lark_md', content: `**要点**\n${points.map((p) => `- ${p}`).join('\n')}` },
    });
  }

  const actions = [];
  if (b.url) {
    actions.push({ tag: 'button', text: { tag: 'plain_text', content: '🔗 打开原视频' }, type: 'primary', url: b.url });
  }
  if (b.file) {
    actions.push({
      tag: 'button',
      text: { tag: 'plain_text', content: '📄 全文' },
      type: 'default',
      value: { t: 'full', f: b.file },
    });
  }
  if (actions.length) elements.push({ tag: 'action', actions });

  return {
    config: { wide_screen_mode: true },
    header: { template: 'blue', title: { tag: 'plain_text', content: b.title || '已入库' } },
    elements,
  };
}

module.exports = { buildCard };
