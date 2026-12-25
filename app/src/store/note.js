const fs = require('fs');
const path = require('path');

const TEMPLATE = fs.readFileSync(path.join(__dirname, 'note.template.md'), 'utf8');

const TITLE_CAP = 15;

function safeName(text, fallback = '未命名') {
  const cleaned = String(text || '')
    .replace(/[\\/:*?"<>|\r\n\t]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 60);
  return cleaned || fallback;
}

function displayTitle(number, title) {
  const t = String(title || '未命名').slice(0, TITLE_CAP);
  return number ? `【${number}】${t}` : t;
}

function fileName(display) {
  return `${safeName(display, '未命名')}.md`;
}

function yamlScalar(s) {
  return `"${String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`;
}

function buildMermaid(nodes) {
  const labels = (Array.isArray(nodes) ? nodes : [])
    .map((n) =>
      String(n == null ? '' : n)
        .replace(/[\r\n]+/g, ' ')
        .replace(/["'[\]{}()|`;]/g, '')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 20)
    )
    .filter(Boolean)
    .slice(0, 6);
  if (labels.length < 2) return '';
  const chain = labels.map((label, i) => `n${i + 1}["${label}"]`).join(' --> ');
  return `flowchart LR\n  ${chain}`;
}

function render(template, data) {
  return String(template)
    .replace(/\{\{#if\s+(\w+)\}\}([\s\S]*?)\{\{\/if\}\}/g, (_, k, inner) => (data[k] ? inner : ''))
    .replace(/\{\{(\w+)\}\}/g, (_, k) => (data[k] == null ? '' : String(data[k])));
}

function buildFrontmatter({ type, title, captured, source, channel, desc, media, audio, clips, duration, resolution, tags }) {
  const lines = ['---'];
  lines.push(`captured: ${captured}`);
  lines.push(`type: ${type}`);
  if (source) lines.push(`source: ${source}`);
  if (channel) lines.push(`channel: ${yamlScalar(channel)}`);
  if (desc && desc !== title) lines.push(`desc: ${yamlScalar(desc)}`);
  if (media) lines.push(`media: ${yamlScalar(media)}`);
  if (audio) lines.push(`audio: ${yamlScalar(audio)}`);
  if (clips) lines.push(`clips: ${yamlScalar(clips)}`);
  if (duration) lines.push(`duration: ${yamlScalar(duration)}`);
  if (resolution) lines.push(`resolution: ${yamlScalar(resolution)}`);
  const list = (Array.isArray(tags) ? tags : []).map((t) => String(t).trim()).filter(Boolean);
  lines.push(list.length ? `tags: [${list.join(', ')}]` : 'tags: []');
  lines.push('---');
  return lines.join('\n');
}

function buildNote({
  type,
  title,
  summary = '',
  points = [],
  flow = [],
  body = '',
  visionBody = '',
  frames = [],
  media = '',
  audio = '',
  clips = '',
  mediaLabel = '',
  source = '',
  channel = '',
  desc = '',
  duration = '',
  resolution = '',
  origin = '',
  number = '',
  imageFile = '',
  tags = [],
}) {
  const captured = new Date().toISOString();
  const data = {
    frontmatter: buildFrontmatter({
      type,
      title,
      captured,
      source,
      channel,
      desc,
      media,
      audio,
      clips,
      duration,
      resolution,
      tags,
    }),
    title: displayTitle(number, title),
    summary,
    origin: origin || type,
    captured,
    channel,
    duration,
    resolution,
    media,
    audio,
    clips,
    mediaLabel: mediaLabel || '原片',
    imageFile,
    flow: buildMermaid(flow),
    points: (Array.isArray(points) ? points : []).map((p) => `- ${p}`).join('\n'),
    body,
    visionBody,
    frames: (Array.isArray(frames) ? frames : []).map((f) => `![[${f}]]`).join('\n'),
  };
  return `${render(TEMPLATE, data).replace(/\n+$/, '')}\n`;
}

module.exports = { TITLE_CAP, safeName, displayTitle, fileName, buildNote, buildMermaid };
