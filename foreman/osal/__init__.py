from __future__ import annotations

import sys

from .base import OS


def current() -> OS:
    if sys.platform == "darwin":
        from .macos import MacOS
        return MacOS()
    raise RuntimeError(f"暂不支持这个系统：{sys.platform}（目前只支持 macOS，Windows 在计划中）")
