# 这几个文件从哪来

`abogus.py` / `sm3.py` / `websign.py` 是**第三方代码**，不是本项目写的。

- 出处：<https://github.com/Evil0ctal/Douyin_TikTok_Download_API>，路径 `src/dtk/signing/native/`
- 许可：Apache-2.0（三个文件头部保留了原版权与算法说明，不要删）
- 取用时间：2026-09-24，对应上游 `main` 分支最后一次提交（2026-09-23）
- **原样搬入，只改了一行**：`abogus.py` 里的
  `from dtk.signing.native.sm3 import sm3_to_array` → `from sm3 import sm3_to_array`
  （本仓库没有 `dtk` 这个包，改成同目录直接导入；`fetch.py` 会把自己的目录加进 `sys.path`）

## 为什么搬它

抖音 2026-09-09 起给 `/aweme/v1/web/aweme/detail/` 加了**双签名**校验，
yt-dlp 只实现了 `a_bogus` 一个，于是永远 403，整条下载链路失效。

这三个文件是**纯标准库实现**（零第三方依赖），容器里现成的 python3 就能跑，
所以不用引新依赖、也不用动镜像基础。它们只负责算签名，取流逻辑在 `fetch.py`。

## 失效了怎么办

抖音换算法时会失效（上一次是 2026-09-09）。失效时的动作：

1. 去上面那个仓库看 `src/dtk/signing/native/` 有没有更新；
2. 有更新就把这三个文件重新搬一遍，并重新应用上面那一行导入改写；
3. 在容器里跑一次 `fetch.py` 验证（见 `docs/设计说明.md` 里那条抖音记录）。

判断"这个仓库还活着"看**最后提交时间**，不看 star——star 更多的 `f2` 那套
最后提交停在 2025-10，早就不管用了。
