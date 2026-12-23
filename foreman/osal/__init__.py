from __future__ import annotations

import sys

from .base import OS


def current() -> OS:
    if sys.platform == "darwin":
        from .macos import MacOS
        return MacOS()
    if sys.platform == "win32":
        from .windows import Windows
        return Windows()
    raise RuntimeError(f"暂不支持这个系统：{sys.platform}（支持 macOS 和 Windows；WSL 里请改在 Windows 本体安装）")
