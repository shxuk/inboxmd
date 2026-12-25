#!/usr/bin/env bash
# 从上游重新搬一次签名实现——抖音换算法、这里的代码失效时用。
#
#   用法：bash src/platforms/douyin/sync.sh <Douyin_TikTok_Download_API 的本地克隆路径>
#
# 出处、许可、只改了哪一行，见同目录 PROVENANCE.md。
set -euo pipefail

UPSTREAM="${1:?用法: sync.sh <Douyin_TikTok_Download_API 的本地克隆路径>}"
SRC="$UPSTREAM/src/dtk/signing/native"
DEST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[ -d "$SRC" ] || { echo "上游路径里没有 $SRC，克隆对吗？" >&2; exit 1; }
echo "上游最后提交：$(git -C "$UPSTREAM" log -1 --format='%h %ad %s' --date=short)"

for f in abogus.py sm3.py websign.py; do
  cp "$SRC/$f" "$DEST/$f"
done

# 上游是包内导入，这里没有 dtk 这个包，改成同目录直接导入（唯一一处改动）
sed -i 's|^from dtk\.signing\.native\.sm3 import sm3_to_array$|from sm3 import sm3_to_array|' "$DEST/abogus.py"
grep -q '^from sm3 import sm3_to_array$' "$DEST/abogus.py" || { echo "导入改写没生效，上游结构可能变了" >&2; exit 1; }

cd "$DEST"
python3 -c "import sys; sys.path.insert(0, '.'); import abogus, websign; print('导入 OK，SALT =', websign.SALT)"

echo "搬完了。接下来必须做的两件事："
echo "  ① 真机验证：在容器里跑一次 fetch.py（命令见 docs/设计说明.md 第四节）"
echo "  ② 把 PROVENANCE.md 里的取用时间改成今天"
