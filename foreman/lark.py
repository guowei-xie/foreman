"""lark-cli 调用：统一身份、重试、超时。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import osal

RETRY_CODES = (9499, 99991400)     # 限频，但 lark-cli 没标成可重试


class Transient(RuntimeError):
    """限频、超时这类过一会儿就可能好的失败。"""


def binary() -> list[str]:
    return osal.current().argv([shutil.which("lark-cli") or "lark-cli"])


def call(args: list[str], cwd: Path | None = None, retries: int = 5, timeout: float = 300, as_user: bool = True) -> dict:
    """返回解析后的 JSON（含 ok / data / error）。限频时退避重试。"""
    env = {**os.environ, "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1", "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1"}
    end, out = time.monotonic() + timeout, {}
    i = 0
    while True:
        try:
            res = subprocess.run([*binary(), *args, *(["--as", "user"] if as_user else [])], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", cwd=cwd, env=env, timeout=max(1.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            return {"ok": False, "transient": True, "error": {"message": f"飞书命令超时：{' '.join(args[:2])}"}}
        except OSError as e:
            return {"ok": False, "error": {"message": f"运行 lark-cli 失败：{e}"}}
        try:
            raw = res.stdout.strip() or res.stderr
            at = re.search(r"^\{", raw, re.M)              # 有的命令会在错误前面多打一行提示，提示里也可能有花括号
            out = json.loads(raw[at.start():] if at else raw)
        except json.JSONDecodeError:
            out = {"ok": False, "error": {"message": (res.stderr or res.stdout)[:300]}}
        err = out.get("error") or {}
        limited = err.get("code") in RETRY_CODES or any(w in str(err.get("message", "")).lower() for w in ("too many", "frequency limit"))
        out["transient"] = bool(limited or err.get("retryable"))
        i += 1
        wait = (15 if limited else 5) * i
        if out.get("ok") or not out["transient"] or i >= retries or time.monotonic() + wait > end:
            return out
        time.sleep(wait)
