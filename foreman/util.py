"""文字处理、脱敏、日志。"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime
from pathlib import Path

from . import config


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {redact(str(msg))}"
    print(line, file=sys.stderr)
    f = config.home() / "state" / "foreman.log"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as h:
        h.write(line + "\n")


def clean_env() -> dict[str, str]:
    """给新会话用的环境变量：不带外层会话的标识；git bash 的位置要留着。"""
    return {k: v for k, v in os.environ.items()
            if k == "CLAUDE_CODE_GIT_BASH_PATH" or not k.startswith(("CLAUDE_CODE_", "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT"))}


def text_of(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "".join(x.get("text", str(x)) if isinstance(x, dict) else str(x) for x in v)
    return str(v)


def tidy(s: str) -> str:
    """通知里不出现本地路径；长链接换成短文字。"""
    s = re.sub(r"`?(?:/Users|/home|/private|/tmp|(?<![A-Za-z])[A-Za-z]:[/\\](?!/))[/\\]?[^\s`，。；）)]*`?", "本地文件", s or "")
    s = re.sub(r"\[(?:https?://[^\]]*)\]\((https?://[^)\s]+)\)", r"[链接](\1)", s)
    s = re.sub(r"(?<![(\[])(https?://[^\s)）\]]+)", r"[链接](\1)", s)
    return s.strip()


def clip(s: str, n: int) -> str:
    """截到 n 字以内，尽量断在句末。"""
    s = s.strip()
    if len(s) <= n:
        return s
    cut = s[:n]
    i = max(cut.rfind(c) for c in "。！？；\n")
    return cut[:i + 1].strip() if i >= n * 0.4 else cut.rstrip("，、,;： ") + "…"


def first_line(s: str) -> str:
    for line in (s or "").splitlines():
        line = line.strip().lstrip("-•· ").strip()
        if line and not line.startswith(("===", "➡️")):
            return line
    return ""


_SECRET_KV = re.compile(
    r"(?i)((?:password|passwd|pwd|密码|口令|secret|app_?secret|client_?secret|api[_-]?key|access[_-]?key|"
    r"secret[_-]?key|token|access_token|refresh_token|authorization)\"?\s*[:：=]\s*\"?)([^\s\"',，;；<>]{4,})")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}")
_SK = re.compile(r"\b(sk|ak|AKIA)[-_]?[A-Za-z0-9]{16,}\b")
_HOOK = re.compile(r"(open-apis/bot/v2/hook/)[\w-]+")


def redact(s: str) -> str:
    s = _BEARER.sub(lambda m: m.group(1) + "***", s)   # 先处理 Bearer，否则下一条只会盖掉「Bearer」一词
    s = _SECRET_KV.sub(lambda m: m.group(0) if m.group(2) in ("Bearer", "***") else m.group(1) + "***", s)
    return _HOOK.sub(r"\1***", _SK.sub("***", s))


def write(path: Path, text: str) -> None:
    """落盘前一律脱敏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact(text), "utf-8")
