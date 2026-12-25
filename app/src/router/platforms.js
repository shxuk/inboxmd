

const REGISTRY = {
  douyin: {
    key: 'douyin',
    name: '抖音',
    detect: (url) => /douyin\.com|iesdouyin\.com/i.test(url),
    saveDir: '抖音转写',
  },
  bilibili: {
    key: 'bilibili',
    name: 'B站',
    // 只认视频与番剧单集：专栏、动态、空间链接照旧当普通文字存，别拖进转写链路
    detect: (url) => /b23\.tv|bilibili\.com\/(video|bangumi\/play\/ep)/i.test(url),
    saveDir: 'B站转写',
  },
};

function detectPlatform(url) {
  for (const p of Object.values(REGISTRY)) {
    if (p.detect(url)) return p;
  }
  return null;
}

function extractUrls(text) {
  return (text || '').match(/https?:\/\/[^\s，。、；）)】》"']+/g) || [];
}

module.exports = { detectPlatform, extractUrls };
