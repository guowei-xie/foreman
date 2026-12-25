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
TASK = "foreman-task.pyw"
# 用一个「有控制台但不显示」的 python 来跑：它再启动的 claude、git、lark-cli 会共用这个控制台，不会一个个闪窗口
TASK_CODE = """# 由 foreman 自动生成，给 Windows 任务计划程序用。
import os, subprocess, sys
from pathlib import Path

home = Path(__file__).resolve().parent.parent
env = {**os.environ, "FOREMAN_HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
       "PYTHONPATH": str(home / "app" / (home / "app" / "CURRENT").read_text("utf-8").strip())}
saved = home / "state" / "task-path.txt"
if saved.exists():
    env["PATH"] = saved.read_text("utf-8") + os.pathsep + env.get("PATH", "")
with open(home / "state" / f"task-{sys.argv[1]}.log", "ab") as log:
    sys.exit(subprocess.run([str(Path(sys.executable).with_name("python.exe")), "-m", "foreman", *sys.argv[1:]],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, creationflags=0x08000000).returncode)
"""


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


def _num(ver: str) -> list[int]:
    return [int(x) for x in ver.split("-")[0].split(".") if x.isdigit()]


def sync() -> str:
    """返回 same / updated / busy（有卡片在处理或正在出简报，先不换）/ older（后台已经更新，这份是旧窗口里的旧插件，不往回换）。"""
    home, ver = config.home(), digest()
    if (home / "bin" / "foreman").exists():
        if ver == current():
            return "same"
        if _num(ver) < _num(current()) and (home / "app" / current()).is_dir():
            return "older"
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
        config.retry(lambda: tmp.rename(dst))
        write_launcher()
        cur = home / "app" / "CURRENT"
        cur.with_suffix(".tmp").write_text(ver, "utf-8")
        config.retry(lambda: cur.with_suffix(".tmp").replace(cur))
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
    q = lambda p: "'" + Path(p).as_posix().replace("'", "'\\''") + "'"
    b.write_text(f"""#!/bin/sh
# 固定入口，由 foreman 自动生成；定时任务和后台会话都用它。
FOREMAN_HOME={q(home)}
export FOREMAN_HOME
PYTHONPATH="$FOREMAN_HOME/app/$(cat "$FOREMAN_HOME/app/CURRENT")"
export PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
exec {q(sys.executable)} -m foreman "$@"
""", "utf-8", newline="\n")
    b.chmod(0o755)
    if sys.platform == "win32":
        (b.parent / TASK).write_text(TASK_CODE, "utf-8")


def env() -> dict[str, str]:
    """用装好的那份引擎所需的环境变量。"""
    return {"FOREMAN_HOME": str(config.home()), "PYTHONPATH": str(config.home() / "app" / current()),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}


def launcher() -> list[str]:
    """定时任务登记用的命令。Windows 任务计划程序不认 sh 脚本，改用 pythonw，也就没有黑窗口。"""
    b = config.home() / "bin"
    if sys.platform != "win32":
        return [str(b / "foreman")]
    w = Path(sys.executable).with_name("pythonw.exe")
    return [str(w if w.exists() else sys.executable), str(b / TASK)]
