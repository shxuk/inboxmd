#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""media_kit 仓库内同步与零漂移校验工具。

权威源：app/src/platforms/media_kit/
Skill 镜像：skill/inboxmd/scripts/（平铺两级目录，兼容 WorkBuddy 等平台的 Skill 包层级限制）

用法：
  python3 sync_media_kit.py --sync              # 将 app 内 media_kit 同步到 skill 目录
  python3 sync_media_kit.py --check             # 校验两份 media_kit 逐字节 SHA256 一致
  python3 sync_media_kit.py --src <dir> --sync  # 从外部权威源（如 kbinbox / layman-dashboard）同步到两边
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

SYNC_EXTS = {".py", ".md"}


def _repo_paths() -> tuple[Path, Path]:
    repo = Path(__file__).resolve().parents[2]
    return (
        repo / "app" / "src" / "platforms" / "media_kit",
        repo / "skill" / "inboxmd" / "scripts",
    )


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _list_files(directory: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not directory.exists():
        return out
    for p in sorted(directory.iterdir()):
        if p.is_file() and p.suffix in SYNC_EXTS:
            out[p.name] = p
    return out


def do_sync(src: Path, dst: Path, *, prune: bool = True) -> int:
    if not src.exists():
        print(f"[err] 源目录不存在：{src}", file=sys.stderr)
        return 1
    dst.mkdir(parents=True, exist_ok=True)
    src_files = _list_files(src)
    dst_files = _list_files(dst)

    if prune:
        for stale in sorted(set(dst_files) - set(src_files)):
            dst_files[stale].unlink()
            print(f"  [del] {stale}")

    for name, sp in src_files.items():
        dp = dst / name
        shutil.copy2(sp, dp)
        print(f"  [sync] {name:20s} sha256={_sha256(dp)[:12]}")

    print(f"[✓] 已同步 {len(src_files)} 个文件：{src} -> {dst}")
    return 0


def do_check(src: Path, dst: Path, *, allow_extra: bool = False) -> int:
    if not src.exists() or not dst.exists():
        print(f"[err] 目录缺失：src={src.exists()} ({src}), dst={dst.exists()} ({dst})", file=sys.stderr)
        return 1
    src_files = _list_files(src)
    dst_files = _list_files(dst)

    ok = True
    names = sorted(src_files) if allow_extra else sorted(set(src_files) | set(dst_files))
    for name in names:
        sp = src_files.get(name)
        dp = dst_files.get(name)
        if sp is None:
            print(f"  [EXTRA] {name} 只存在于目标 {dst}")
            ok = False
        elif dp is None:
            print(f"  [MISS ] {name} 缺失于目标 {dst}")
            ok = False
        elif _sha256(sp) != _sha256(dp):
            print(f"  [DIFF ] {name} src={_sha256(sp)[:12]} dst={_sha256(dp)[:12]}")
            ok = False
        else:
            print(f"  [OK   ] {name:20s} sha256={_sha256(sp)[:12]}")
    if allow_extra and (dst / "media_kit").exists():
        print(f"  [NEST ] 发现遗留嵌套目录 {dst / 'media_kit'}（违反 Skill 两级目录限制）")
        ok = False
    if ok:
        print(f"[✓] media_kit 完全一致（{len(src_files)} 个文件）")
        return 0
    print("[!] media_kit 存在漂移，请运行 --sync 对齐", file=sys.stderr)
    return 1


def main() -> int:
    app_mk, skill_mk = _repo_paths()
    parser = argparse.ArgumentParser(description="InboxMD media_kit 同步与一致性校验")
    parser.add_argument("--src", type=Path, default=None, help="外部源目录（可选；默认以 app 内 media_kit 为源）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sync", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()

    if args.src:
        if args.sync:
            rc1 = do_sync(args.src, app_mk, prune=True)
            rc2 = do_sync(app_mk, skill_mk, prune=False) if rc1 == 0 else rc1
            return rc2
        rc1 = do_check(args.src, app_mk, allow_extra=False)
        rc2 = do_check(app_mk, skill_mk, allow_extra=True)
        return 0 if (rc1 == 0 and rc2 == 0) else 1

    if args.sync:
        return do_sync(app_mk, skill_mk, prune=False)
    return do_check(app_mk, skill_mk, allow_extra=True)


if __name__ == "__main__":
    raise SystemExit(main())
