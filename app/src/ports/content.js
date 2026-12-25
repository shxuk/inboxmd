function parseContent(messageType, contentJson) {
  let c = {};
  try {
    c = JSON.parse(contentJson || '{}');
  } catch {
    c = {};
  }

  switch (messageType) {
    case 'text':
      return { text: c.text || '' };

    case 'image':
      return { text: '', kind: 'image', imageKey: c.image_key || '' };

    case 'audio':
      return { text: '', kind: 'audio', fileKey: c.file_key || '', duration: c.duration || 0 };

    case 'file':
    case 'media':
      return { text: '', kind: 'file', fileKey: c.file_key || '', fileName: c.file_name || '' };

    default:
      return { text: c.text || '' };
  }
}

const IMAGE_EXT_BY_TYPE = {
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
  'image/pjpeg': 'jpg',
  'image/png': 'png',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'image/bmp': 'bmp',
  'image/tiff': 'tiff',
  'image/heic': 'heic',
  'image/heif': 'heif',
  'image/avif': 'avif',
};

function extFromContentType(contentType) {
  const m = String(contentType || '')
    .split(';')[0]
    .trim()
    .toLowerCase();
  return IMAGE_EXT_BY_TYPE[m] || '';
}

function extFromMagic(buf) {
  const b = buf && buf.length ? buf : null;
  if (!b || b.length < 4) return '';
  if (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return 'jpg';
  if (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return 'png';
  if (b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46) return 'gif';
  if (b[0] === 0x42 && b[1] === 0x4d) return 'bmp';
  if (b.slice(0, 4).toString('latin1') === 'RIFF' && b.slice(8, 12).toString('latin1') === 'WEBP') return 'webp';
  if (b.slice(4, 12).toString('latin1').startsWith('ftyp')) {
    const brand = b.slice(8, 12).toString('latin1');
    if (brand.startsWith('hei') || brand.startsWith('mif')) return 'heic';
    if (brand.startsWith('avi')) return 'avif';
  }
  return '';
}

function imageExt(buf, contentType) {
  return extFromContentType(contentType) || extFromMagic(buf) || 'jpg';
}

module.exports = { parseContent, extFromContentType, extFromMagic, imageExt };
