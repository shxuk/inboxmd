# B站取流依赖从哪来

`fetch.py` 是**本项目写的**，但它自己不实现 B站接口，取流全部交给 `yutto`。

- 出处：<https://github.com/yutto-dev/yutto>
- 许可：**GPL-3.0**
- 安装方式：`pip install yutto`，版本在 `deploy/Dockerfile` 里写死（当前 `2.3.1`）
- 调用方式：**独立子进程**，只经由 CLI 传参、读 stdout，不 import 它的模块，也不改它的源码
- 取用时间：2026-10-27，实测版本 `yutto 2.3.1`

## 为什么用它，而不是自己算签名

B站网页端的 wbi 签名与风控是持续变化的私有接口，社区里整理这些接口的
`SocialSisterYi/bilibili-API-collect` 已在 2026-01-28 因律师函永久关停，
自己实现既有合规风险、维护成本也高。yutto 是专做 B站的活跃项目，
短链、分 P、登录态、纯音频下载都已经处理好，我们只包一层稳定契约。

## 许可证影响

以独立进程调用不构成衍生作品，本仓库代码不因此变成 GPL。
但镜像里**分发**了 GPL-3.0 程序，需要能说明来源与许可证：本文档 + Dockerfile 里的版本号就是这份说明。
自用部署没有额外义务；若要把镜像对外分发，记得同时提供 yutto 的源码获取方式。

## 失效了怎么办

1. 先看 `yutto --help` 里 `--audio-only`、`-aq`、`--output-format-audio-only`、`-tp`、`--auth`、`--no-danmaku`、`--no-subtitle`、`--no-cover` 是否还在；
2. 升级版本时同步改 `deploy/Dockerfile` 的 pin，并跑一次 `fetch.py` 回归；
3. B站改风控时优先升级 yutto，而不是在本文件里加签名逻辑。
