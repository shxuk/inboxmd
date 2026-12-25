const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const {
  isDashScopeConfig,
  normalizeBase,
  normalizeModel,
  transcribeDashScope,
} = require('../src/shared/dashscope_asr');

test('dashscope_asr：正确识别 provider、规范化 base_url 与拦截模型名拼写漂移', () => {
  assert.strictEqual(
    isDashScopeConfig({ baseUrl: 'https://dashscope.aliyuncs.com', model: 'qwen-audio-3.1-asr-flash-filetrans' }),
    true
  );
  assert.strictEqual(isDashScopeConfig({ provider: 'dashscope', baseUrl: 'http://proxy', model: 'm' }), true);
  assert.strictEqual(isDashScopeConfig({ provider: 'openai', baseUrl: 'https://dashscope.aliyuncs.com', model: 'qwen-audio-3.1-asr-flash-filetrans' }), false);
  assert.strictEqual(normalizeBase('https://dashscope.aliyuncs.com/compatible-mode/v1/'), 'https://dashscope.aliyuncs.com');
  assert.strictEqual(normalizeModel('qwen-audio-3.1-asr-flash-transcription'), 'qwen-audio-3.1-asr-flash-filetrans');
  assert.strictEqual(normalizeModel(''), 'qwen-audio-3.1-asr-flash-filetrans');
});

test('dashscope_asr：异步提交、轮询并拼接转写结果', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'inboxmd-ds-test-'));
  const seg = path.join(dir, 'seg_0000.m4a');
  fs.writeFileSync(seg, Buffer.from('fake-m4a-bytes'));

  let polls = 0;
  const fakeFetch = async (url, options = {}) => {
    if (url.endsWith('/api/v1/services/audio/asr/transcription')) {
      const body = JSON.parse(options.body);
      assert.strictEqual(body.model, 'qwen-audio-3.1-asr-flash-filetrans');
      assert.ok(body.input.file_urls[0].startsWith('data:audio/mp4;base64,'));
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ output: { task_id: 'task-123' } }),
      };
    }
    if (url.endsWith('/api/v1/tasks/task-123')) {
      polls += 1;
      if (polls === 1) {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ output: { task_status: 'RUNNING' } }),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () =>
          JSON.stringify({
            output: {
              task_status: 'SUCCEEDED',
              results: [{ transcription_url: 'https://result.example/doc.json' }],
            },
          }),
      };
    }
    if (url === 'https://result.example/doc.json') {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ transcripts: [{ text: '你好，' }, { text: '世界。' }] }),
      };
    }
    throw new Error(`unexpected url: ${url}`);
  };

  try {
    const res = await transcribeDashScope(seg, {
      apiKey: 'sk-test',
      segments: [seg],
      fetchFn: fakeFetch,
      pollMs: 10,
    });
    assert.strictEqual(res.ok, true);
    assert.strictEqual(res.text, '你好，世界。');
    assert.strictEqual(polls, 2);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
