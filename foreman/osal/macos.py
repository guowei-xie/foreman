from __future__ import annotations

import fcntl
import hashlib
import os
import plistlib
import shlex
import shutil
import signal
import subprocess
from datetime import datetime
from pathlib import Path

from .. import config
from .base import OS

AGENTS = Path("~/Library/LaunchAgents").expanduser()


SCRIPTS = {
    "Apple_Terminal": 'tell application "Terminal"\nactivate\ndo script "%s"\nend tell',
    "iTerm.app": """tell application "iTerm"
activate
if (count of windows) = 0 then
create window with default profile
else
tell current window to create tab with default profile
end if
tell current session of current window to write text "%s"
end tell""",
    "ghostty": """tell application "Ghostty"
activate
set cfg to new surface configuration
set initial input of cfg to "%s" & linefeed
if (count of windows) = 0 then
new window with configuration cfg
else
new tab in front window with configuration cfg
end if
end tell""",
}


def _ok(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _escaped(text: str) -> str:
    """放进 AppleScript 双引号字符串里。"""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _osascript(script: str) -> bool:
    return _ok(["/usr/bin/osascript", "-e", script])


class MacOS(OS):
    name = "macos"

    def try_lock(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path, "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            f.close()
            return None

    def popen_args(self) -> dict:
        return {"start_new_session": True}

    def kill_tree(self, pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def started_at(self, pid: int) -> float | None:
        r = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, env={"LC_ALL": "C"})
        try:
            return datetime.strptime(" ".join(r.stdout.split()), "%a %b %d %H:%M:%S %Y").timestamp()
        except ValueError:
            return None

    def open_terminal(self, argv: list[str], cwd: Path) -> str:
        """在当前所在的终端里开新标签；认不出是哪个终端，或没开成，就用系统自带的「终端」。"""
        line = f"cd {shlex.quote(str(cwd))} && {shlex.join(argv)}"
        esc = _escaped(line)
        app = os.environ.get("TERM_PROGRAM", "")
        if app == "rex" and self._rex(argv, cwd):
            return "Rex 的新标签"
        for name, label in (("iTerm.app", "iTerm 的新标签"), ("ghostty", "Ghostty 的新标签")):
            if app == name and _osascript(SCRIPTS[name] % esc):
                return label
        return "新的「终端」窗口" if _osascript(SCRIPTS["Apple_Terminal"] % esc) else ""

    @staticmethod
    def _rex(argv: list[str], cwd: Path) -> bool:
        cli = shutil.which("rex") or os.path.join(os.environ.get("REX_BIN_DIR", ""), "rex")
        # --interactive：读 ~/.zshrc 之类，和用户自己开的标签环境一致
        return _ok([cli, "run", "--interactive", "--cwd", str(cwd), "--json", "--", *argv])

    def open_url(self, url: str) -> bool:
        return subprocess.run(["/usr/bin/open", url], capture_output=True).returncode == 0

    # ---- launchd
    @staticmethod
    def label(job: str) -> str:
        """默认数据目录用固定名字；另设了 FOREMAN_HOME 的（测试、多实例）带后缀，互不影响。"""
        h = config.home()
        tag = "" if h == Path("~/.foreman").expanduser() else "." + hashlib.sha1(str(h).encode()).hexdigest()[:6]
        return f"dev.foreman{tag}.{job}"

    def _load(self, job: str, args: list[str], extra: dict) -> None:
        lab, out = self.label(job), str(config.home() / "state" / f"launchd-{job}.log")
        env = {"HOME": str(Path.home()), "LANG": "zh_CN.UTF-8", "FOREMAN_HOME": str(config.home()),
               "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        AGENTS.mkdir(parents=True, exist_ok=True)
        (config.home() / "state").mkdir(parents=True, exist_ok=True)
        f = AGENTS / f"{lab}.plist"
        f.write_bytes(plistlib.dumps({"Label": lab, "ProgramArguments": args, "EnvironmentVariables": env, "ProcessType": "Background",
                                      "StandardOutPath": out, "StandardErrorPath": out, **extra}))
        dom = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", f"{dom}/{lab}"], capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", dom, str(f)], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"注册定时任务失败：{r.stderr.strip()}")

    def schedule(self, jobs: dict[str, list[str]]) -> None:
        for job, args in jobs.items():
            self._load(job, args, {"StartInterval": 60})

    def schedule_current(self, jobs: dict[str, list[str]]) -> bool:
        for job, args in jobs.items():
            f = AGENTS / f"{self.label(job)}.plist"
            d = plistlib.loads(f.read_bytes()) if f.exists() else {}
            if d.get("ProgramArguments") != args or d.get("StartInterval") != 60:
                return False
        return True

    def unschedule(self) -> None:
        for job in ("poll", "collect"):
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{self.label(job)}"], capture_output=True)
            (AGENTS / f"{self.label(job)}.plist").unlink(missing_ok=True)

    def schedule_status(self) -> dict[str, bool]:
        return {job: subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{self.label(job)}"], capture_output=True).returncode == 0
                for job in ("poll", "collect")}
