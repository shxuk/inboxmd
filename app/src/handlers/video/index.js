const fs = require('fs');
const path = require('path');

const configModule = require('../../config');
const { settings } = configModule;
const { run } = require('../../shared/run');
const asr = require('../../shared/asr');
const media = require('./media');
const { chatWithImage } = require('../../shared/llm');
const { formatTranscript, enrich } = require('../../shared/polish');
const note = require('../../store/note');
const store = require('../../store/disk');
const number = require('../../store/number');
const tmp = require('../../shared/tmp');
const log = require('../../shared/log');

const DL_TIMEOUT = 300000;

const PYTHON = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
const DOUYIN_FETCH = path.join(__dirname, '..', '..', 'platforms', 'douyin', 'fetch.py');
const DOUYIN_FETCH_TIMEOUT = DL_TIMEOUT;
const BILIBILI_FETCH = path.join(__dirname, '..', '..', 'platforms', 'bilibili', 'fetch.py');
const BILIBILI_FETCH_TIMEOUT = Number(process.env.BILIBILI_FETCH_TIMEOUT_MS || 600000);
const MEDIA_DIR = '🎞️媒体库';

const VISION_PROMPT = `用一到两句话描述这帧画面里的关键信息。
如果画面里有文字（字幕、标题、PPT、步骤清单、菜谱用量），原样抄出来，人名、数字、日期尤其要抄准；
没有文字就描述画面内容。
只输出这一两句，不要前言后语。`;

function lastLine(out) {
  const lines = String(out || '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  return lines.length ? lines[lines.length - 1] : '';
}

function parseResult(stdout) {
  try {
    const r = JSON.parse(lastLine(stdout));
    return r && typeof r === 'object' ? r : null;
  } catch {
    return null;
  }
}

function fail(reason, detail, cookieUsable) {
  let code = reason || 'DL_FAIL';
  if (code === 'NEED_COOKIE') code = cookieUsable ? 'COOKIE_EXPIRED' : 'COOKIE_MISSING';
  const err = new Error(detail || code);
  err.code = code;
  return err;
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

async function sidecarFetch({ script, out, url, cookiePath, timeout, label, cookieHint, audioOnly, extraArgs = [] }) {
  const args = [script, '--url', url, '--out', out, ...extraArgs];

  const cookieUsable = cookieFileUsable(cookiePath);
  if (cookieUsable) {
    args.push('--cookies', cookiePath);
  } else if (cookieHint) {
    log.warn(cookieHint);
  }

  let stdout;
  try {
    ({ stdout } = await run(PYTHON, args, { timeout }));
  } catch (e) {
    const res = parseResult(e.stdout);
    if (res && res.ok === false) throw fail(res.reason, res.detail, cookieUsable);
    const detail = String(e.stderr || e.stdout || e.message || '').slice(0, 1500);
    const reason = e.killed || /timed out/i.test(detail) ? 'DL_TIMEOUT' : 'DL_FAIL';
    throw fail(reason, `${label}取流失败：${detail}`, cookieUsable);
  }

  const res = parseResult(stdout);
  if (!res) throw fail('DL_FAIL', `${label}取流没打出可解析的结果：${String(stdout).slice(-300)}`, cookieUsable);
  if (!res.ok) throw fail(res.reason, res.detail, cookieUsable);
  if (!res.file || !fs.existsSync(res.file)) {
    throw fail('DL_FAIL', '侧车报告成功，但磁盘上没有媒体文件', cookieUsable);
  }
  const actualAudioOnly = res.audio_only != null ? Boolean(res.audio_only) : Boolean(audioOnly);
  return {
    file: res.file,
    audioFile: res.audio_file && fs.existsSync(res.audio_file) ? res.audio_file : '',
    clips: Array.isArray(res.clips) ? res.clips : [],
    metaFile: res.meta_file && fs.existsSync(res.meta_file) ? res.meta_file : '',
    probe: res.probe && typeof res.probe === 'object' ? res.probe : null,
    id: String(res.id || res.aweme_id || res.bvid || '').trim(),
    title: res.title,
    channel: res.author,
    desc: res.desc,
    audioOnly: actualAudioOnly,
  };
}

function commonAiArgs(cfg = configModule.config, { keepVideo = true } = {}) {
  const prep = keepVideo && cfg.ai_media_prep !== false;
  const maxMb = Number(cfg.ai_max_file_mb) > 0 ? Number(cfg.ai_max_file_mb) : 90;
  return [
    prep ? '--ai-prep' : '--no-ai-prep',
    keepVideo ? '--extract-audio' : '--no-extract-audio',
    '--max-mb',
    String(maxMb),
  ];
}

async function douyinFetch({ url, work, keepVideo = true }) {
  const cfg = configModule.config || {};
  const gear = String(cfg.video_gear || 'ai').trim() || 'ai';
  return sidecarFetch({
    script: DOUYIN_FETCH,
    out: path.join(work, 'douyin.mp4'),
    url,
    cookiePath: settings.douyinCookies,
    timeout: DOUYIN_FETCH_TIMEOUT,
    label: '抖音',
    cookieHint: '未配置可用的 DOUYIN_COOKIES，抖音取流大概率会被判成没有登录态',
    extraArgs: ['--gear', gear, ...commonAiArgs(cfg, { keepVideo })],
  });
}

async function bilibiliFetch({ url, work, keepVideo = true }) {
  const cfg = configModule.config || {};
  const mode = !keepVideo
    ? 'audio'
    : String(cfg.bilibili_mode || 'video').trim().toLowerCase() === 'audio'
      ? 'audio'
      : 'video';
  const gear = String(cfg.video_gear || 'ai').trim() || 'ai';
  return sidecarFetch({
    script: BILIBILI_FETCH,
    out: path.join(work, mode === 'audio' ? 'bilibili.m4a' : 'bilibili.mp4'),
    url,
    cookiePath: settings.bilibiliCookies,
    timeout: BILIBILI_FETCH_TIMEOUT,
    label: 'B站',
    cookieHint: '未配置 BILIBILI_COOKIES，B站按匿名取流（清晰度与会员内容会受限）',
    audioOnly: mode === 'audio',
    extraArgs: ['--mode', mode, '--gear', gear, ...commonAiArgs(cfg, { keepVideo })],
  });
}

const FETCHERS = { douyin: douyinFetch, bilibili: bilibiliFetch };

function fetcherFor(platform, override) {
  if (override) return override;
  return (platform && FETCHERS[platform.key]) || douyinFetch;
}

function extractMeta(info = {}) {
  const flat = (s) => String(s || '').replace(/\s*\n\s*/g, ' ').replace(/\s+/g, ' ').trim();
  return {
    title: flat(info.title),
    channel: flat(info.channel || info.uploader),
    desc: flat(info.description),
  };
}

function extractTags(desc) {
  const out = [];
  const re = /#([\u4e00-\u9fa5A-Za-z0-9_]+)/g;
  let m;
  while ((m = re.exec(String(desc || '')))) {
    const t = m[1].trim();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

async function probeMedia(mediaPath) {
  try {
    const { stdout } = await run(
      'ffprobe',
      ['-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', mediaPath],
      { timeout: 30000 }
    );
    const raw = JSON.parse(stdout);
    const v = (raw.streams || []).find((s) => s.codec_type === 'video') || {};
    const sec = Math.round(Number((raw.format || {}).duration) || 0);
    return {
      duration: sec > 0 ? `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}` : '',
      resolution: v.width && v.height ? `${v.width}x${v.height}` : '',
    };
  } catch (e) {
    log.warn(`视频信息探测失败（不影响转写）：${String(e.message || e).slice(0, 120)}`);
    return {};
  }
}

async function handleVideo(args) {
  const work = tmp.mkTmpDir('video');
  try {
    return await runVideo({ ...args, work });
  } finally {
    tmp.cleanDir(work);
  }
}

async function runVideo({ url, platform, onStage, onCode, work, fetcher, keepVideo, transcribe }) {
  const say = typeof onStage === 'function' ? onStage : () => {};
  const shouldKeepVideo = keepVideo != null ? Boolean(keepVideo) : configModule.config.keep_video !== false;
  const shouldTranscribe = transcribe != null ? Boolean(transcribe) : configModule.config.asr_enabled !== false;

  if (shouldTranscribe && !(await asr.hasFfmpeg())) {
    log.err('处理视频失败：环境里没有 ffmpeg');
    return { ok: false, reason: 'NO_FFMPEG' };
  }

  let info = {};
  let videoId = '';
  let mediaPath;
  let hiqAudioPath = '';
  let clips = [];
  let metaFilePath = '';
  let audioOnly = false;
  try {
    const got = await fetcherFor(platform, fetcher)({ url, work, keepVideo: shouldKeepVideo });
    mediaPath = got.file;
    videoId = String(got.id || '').trim();
    hiqAudioPath = got.audioFile || '';
    clips = Array.isArray(got.clips) ? got.clips : [];
    metaFilePath = got.metaFile || '';
    audioOnly = got.audioOnly;
    info = extractMeta({ title: got.title, channel: got.channel, description: got.desc });
    log.info(`取流完成：${path.basename(mediaPath)}`);
  } catch (e) {
    log.err(`${(platform && platform.name) || '视频'}下载失败（${e.code || 'DL_FAIL'}）`, e);
    return { ok: false, reason: e.code || 'DL_FAIL', detail: e.message };
  }
  log.info(`元数据：标题=${info.title || '(没取到，稍后交给 AI 起)'}｜博主=${info.channel || '(没有)'}`);

  const initialTags = extractTags(info.desc);
  const code = number.allocate();
  if (typeof onCode === 'function') await onCode(code);

  const mediaInfo = await probeMedia(mediaPath);

  let body = '';
  let visionBody = '';
  let frameFiles = [];
  let meta = { title: '', summary: '', points: [], flow: [] };
  let via = 'none';

  if (shouldTranscribe) {
    let wav;
    say({ stage: 'extracting' });
    try {
      wav = await asr.toWav(mediaPath, work);
    } catch (e) {
      log.err('抽音频失败', e);
      return { ok: false, reason: 'NO_AUDIO' };
    }

    say({ stage: 'transcribing', done: 0, total: 0 });
    const framesPromise =
      configModule.config.frame_extract_enabled !== false && !audioOnly && shouldKeepVideo
        ? media
            .extractFrames(mediaPath, work, { count: configModule.config.frame_count || 4 })
            .then((files) => {
              log.info(`关键帧抽取：${files.length} 帧`);
              return files;
            })
            .catch((e) => {
              log.warn('关键帧抽取失败（不影响转写）', e);
              return [];
            })
        : Promise.resolve([]);

    const tr = await asr.transcribeAuto(wav, {
      onProgress: (done, total) => say({ stage: 'transcribing', done, total }),
    });
    frameFiles = await framesPromise;
    if (!tr.ok) {
      log.err(`转写失败：${tr.error}`);
      return { ok: false, reason: 'ASR_FAIL', detail: tr.error };
    }
    via = tr.via || 'cloud';

    say({ stage: 'organizing' });
    let visionLines = [];
    if (configModule.config.vision_enhance === true && frameFiles.length) {
      for (const f of frameFiles) {
        try {
          const t = await chatWithImage(VISION_PROMPT, f);
          if (t && t.trim()) visionLines.push(t.trim());
        } catch (e) {
          log.warn(`画面识别失败（跳过该帧）：${String(e.message || e).slice(0, 120)}`);
        }
      }
    }
    visionBody = visionLines.join('\n\n');
    body = await formatTranscript(tr.text);
    const enrichText = visionBody ? `${tr.text}\n\n[画面信息]\n${visionBody}` : tr.text;
    meta = await enrich(enrichText);
  } else {
    body = '（按收藏夹策略仅下载视频，未执行音频转写）';
    meta = { title: '', summary: '仅下载视频（未转写）', points: [], flow: [] };
  }

  const title = meta.title || info.title || '未命名视频';

  let mediaRel = '';
  let audioRel = '';
  let clipsLabel = '';
  let frameRels = [];
  if (shouldKeepVideo || frameFiles.length) {
    try {
      const mediaRoot = path.join(settings.inboxDir, MEDIA_DIR);
      fs.mkdirSync(mediaRoot, { recursive: true });

      if (shouldKeepVideo) {
        const ext = path.extname(mediaPath) || '.mp4';
        const baseLabel = note.safeName(note.displayTitle(code, title), '未命名视频');
        const vName = `${baseLabel}-副本${ext}`;
        const vPath = store.uniquePath(mediaRoot, vName);
        fs.copyFileSync(mediaPath, vPath);
        mediaRel = `${MEDIA_DIR}/${path.basename(vPath)}`;

        if (hiqAudioPath && hiqAudioPath !== mediaPath && fs.existsSync(hiqAudioPath)) {
          const aExt = path.extname(hiqAudioPath) || '.m4a';
          const aPath = path.join(mediaRoot, `${baseLabel}-原声${aExt}`);
          fs.copyFileSync(hiqAudioPath, aPath);
          audioRel = `${MEDIA_DIR}/${path.basename(aPath)}`;
        }

        const storedClips = [];
        if (clips.length) {
          const clipsDirName = `${path.basename(vPath, path.extname(vPath))}.clips`;
          const clipsDestDir = path.join(mediaRoot, clipsDirName);
          fs.mkdirSync(clipsDestDir, { recursive: true });
          for (const clip of clips) {
            if (clip && clip.file && fs.existsSync(clip.file)) {
              const cName = path.basename(clip.file);
              const cDest = path.join(clipsDestDir, cName);
              fs.copyFileSync(clip.file, cDest);
              storedClips.push({ ...clip, file: cDest, rel: `${MEDIA_DIR}/${clipsDirName}/${cName}` });
            }
          }
          if (storedClips.length) {
            clipsLabel = `${MEDIA_DIR}/${clipsDirName}（${storedClips.length} 段）`;
          }
        }

        if (metaFilePath && fs.existsSync(metaFilePath)) {
          try {
            const metaObj = JSON.parse(fs.readFileSync(metaFilePath, 'utf8'));
            metaObj.video_file = vPath;
            if (audioRel) metaObj.audio_file = path.join(settings.inboxDir, audioRel);
            if (storedClips.length) metaObj.clips = storedClips;
            const mPath = `${vPath.slice(0, -ext.length)}.meta.json`;
            fs.writeFileSync(mPath, JSON.stringify(metaObj, null, 2) + '\n', 'utf8');
          } catch (e) {
            log.warn(`写入 meta.json 失败（不影响笔记落盘）：${String(e.message || e).slice(0, 120)}`);
          }
        }
      }

      if (frameFiles.length) {
        const dirName = store.uniqueSubdir(mediaRoot, note.safeName(title, '未命名视频'));
        const destDir = path.join(mediaRoot, dirName);
        for (const f of frameFiles) {
          fs.copyFileSync(f, path.join(destDir, path.basename(f)));
          frameRels.push(`${MEDIA_DIR}/${dirName}/${path.basename(f)}`);
        }
      }
      log.info(`媒体入库：原文件${mediaRel ? '✓' : '×'}（${mediaRel || '未留存'}），关键帧 ${frameRels.length} 张`);
    } catch (e) {
      log.err('媒体资产入库失败（笔记照常落盘）', e);
    }
  }

  const md = note.buildNote({
    type: '视频',
    title,
    summary: meta.summary,
    points: meta.points,
    flow: meta.flow,
    body,
    visionBody,
    frames: frameRels,
    media: mediaRel,
    audio: audioRel,
    clips: clipsLabel,
    source: url,
    channel: info.channel,
    desc: info.desc,
    duration: mediaInfo.duration,
    resolution: mediaInfo.resolution,
    origin: (platform && platform.name) || '视频',
    mediaLabel: audioOnly ? '原音频' : '原片',
    number: code,
    tags: initialTags,
  });

  const subDir = (platform && platform.saveDir) || '视频转写';
  const file = store.saveText(subDir, note.fileName(note.displayTitle(code, title)), md);
  number.register(code, file);

  return {
    ok: true,
    file,
    media: mediaRel,
    title: note.displayTitle(code, title),
    body,
    videoId,
    platformKey: (platform && platform.key) || 'douyin',
    brief: {
      title: note.displayTitle(code, title),
      summary: meta.summary,
      points: meta.points,
      url,
      file: path.relative(settings.inboxDir, file),
      origin: (platform && platform.name) || '视频',
      channel: info.channel,
      duration: mediaInfo.duration,
    },
    via,
  };
}

module.exports = { handleVideo, extractMeta, extractTags, probeMedia };
