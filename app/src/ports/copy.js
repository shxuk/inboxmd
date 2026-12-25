const HELP = `我在，你把东西丢给我就行。

• 发一段文字 → 存成速记（不经过 AI，原样保存）
• 发图片 → 认出图里的字，整理成笔记
• 发语音 → 转成文字，整理成笔记
• 发文件 → 原样收进附件
• 发链接 → 下载 → 转写 → 整理成笔记（原视频存进媒体库）

回执是机械的，编号会带上：
  收到文字【001】已存盘。
  收到图片【002】已存盘。
  收到语音【003】，转写后存盘，并发送md卡片。
  收到链接【004】，转写后存盘，并发送md卡片。

命令：
  帮助 = 这条
  状态 = 看看我现在怎么样
  同步收藏 = 立刻检查一次抖音收藏夹`;

const FAIL_COOKIE = '抖音 cookie 失效了，重新导出更新一下，再把这条链接发我一次。';

const FAIL_NET = '取流网络失败';

const FAIL_TEXT = {
  COOKIE_MISSING: FAIL_COOKIE,
  COOKIE_EXPIRED: FAIL_COOKIE,
  DL_NET: FAIL_NET,
  DL_TIMEOUT: FAIL_NET,
};

const FAIL_DEFAULT = '这条处理失败了（故障）。';

const FAIL_BUSY = '这个会话上一条还在转写，等它跑完再发。';

function receiptFor(result) {
  const reason = result && result.reason;
  return FAIL_TEXT[reason] || FAIL_DEFAULT;
}

module.exports = { HELP, receiptFor, FAIL_DEFAULT, FAIL_BUSY };
