#!/usr/bin/env python3
"""抖音收藏夹列表薄入口：统一委托给同源核心 app/src/platforms/media_kit/cli.py。"""
from __future__ import annotations

import os
import sys

MEDIA_KIT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "media_kit"))
if MEDIA_KIT_DIR not in sys.path:
    sys.path.insert(0, MEDIA_KIT_DIR)

import cli  # noqa: E402


def main() -> int:
    return cli.main(["favorites", "--platform", "douyin", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
