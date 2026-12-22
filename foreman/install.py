"""把引擎从插件目录拷到 ~/.foreman/app/<版本>/，并维护固定入口 ~/.foreman/bin/foreman。

插件每次升级，安装路径都会变；定时任务和放行的命令只认固定入口，所以引擎必须拷出来。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
from pathlib import Path

from . import __version__, config, osal

SRC = Path(__file__).resolve().parent.parent


def _files(root: Path) -> list[Path]:
    return sorted(f for f in (root / "foreman").rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix in (".py", ".md"))


def digest(root: Path = SRC) -> str:
    h = hashlib.sha1()
    for f in _files(root):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return f"{__version__}-{h.hexdigest()[:10]}"


def current() -> str:
    f = config.home() / "app" / "CURRENT"
    return f.read_text("utf-8").strip() if f.exists() else ""


def sync() -> str:
    """返回 same / updated / busy（有卡片在处理或正在出简报，先不换）。"""
    home, ver = config.home(), digest()
    if ver == current() and (home / "bin" / "foreman").exists():
        return "same"
    (home / "state").mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    lock, lock2 = (osal.current().try_lock(home / "state" / n) for n in ("poll.lock", "collect.lock"))
    if not lock or not lock2:
        for x in filter(None, (lock, lock2)):
            x.close()
        return "busy"
    try:
        dst = home / "app" / ver
        tmp = dst.with_name(ver + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        for f in _files(SRC):
            to = tmp / f.relative_to(SRC)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, to)
        shutil.rmtree(dst, ignore_errors=True)
        tmp.rename(dst)
        write_launcher()
        cur = home / "app" / "CURRENT"
        cur.with_suffix(".tmp").write_text(ver, "utf-8")
        cur.with_suffix(".tmp").replace(cur)
        old = sorted((d for d in (home / "app").iterdir() if d.is_dir() and d != dst), key=lambda d: -d.stat().st_mtime)
        for d in old[1:]:                             # 留上一版，方便退回
            shutil.rmtree(d, ignore_errors=True)
        return "updated"
    finally:
        lock.close()
        lock2.close()


def write_launcher() -> None:
    home = config.home()
    b = home / "bin" / "foreman"
    b.parent.mkdir(parents=True, exist_ok=True)
    q = lambda p: "'" + str(p).replace("'", "'\\''") + "'"
    b.write_text(f"""#!/bin/sh
# 固定入口，由 foreman 自动生成；定时任务和后台会话都用它。
FOREMAN_HOME={q(home)}
export FOREMAN_HOME
PYTHONPATH="$FOREMAN_HOME/app/$(cat "$FOREMAN_HOME/app/CURRENT")"
export PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
exec {q(sys.executable)} -m foreman "$@"
""", "utf-8")
    b.chmod(0o755)


def launcher() -> list[str]:
    return [str(config.home() / "bin" / "foreman")]
