"""Windows：任务计划程序、文件锁、进程、打开终端。

只在 Windows 上有的模块都在用到时才导入，这样登记内容、命令解析等逻辑在别的系统上也能测。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

from .. import config
from ..util import clean_env
from .base import OS

NO_WINDOW, NEW_GROUP, NEW_CONSOLE = 0x08000000, 0x00000200, 0x00000010

TASK = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>foreman 主动助理：{job}</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition><Interval>PT1M</Interval></Repetition>
      <StartBoundary>2020-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>{sid}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{command}</Command><Arguments>{arguments}</Arguments><WorkingDirectory>{cwd}</WorkingDirectory></Exec>
  </Actions>
</Task>
"""


def _run(argv: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    """系统自带的命令按本机代码页输出，不是 UTF-8。"""
    enc = "oem" if os.name == "nt" else "utf-8"
    return subprocess.run(argv, capture_output=True, text=True, encoding=enc, errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW if os.name == "nt" else 0)


def unshim(path: str) -> list[str]:
    """npm 装的命令是 .cmd 转发脚本，经过 cmd.exe 会弄坏引号、换行和长参数；找出它真正运行的程序直接调用。"""
    p = Path(path)
    if p.suffix.lower() not in (".cmd", ".bat"):
        return [path]
    try:
        text = p.read_text("utf-8", errors="replace")
    except OSError:
        return [path]
    hits = re.findall(r'"%(?:~dp0|dp0%)\\?([^"%]+\.(?:exe|c?js|mjs))"', text, re.I)
    for rel in (h for h in hits if h.lower() != "node.exe"):
        target = p.parent / rel.replace("\\", "/")
        if not target.exists():
            continue
        if target.suffix.lower() == ".exe":
            return [str(target)]
        native = target.parent.parent / "bin" / (p.stem + ".exe")      # 脚本只是再转发给同一个包里的原生程序
        if native.exists():
            return [str(native)]
        node = p.parent / "node.exe"
        return [str(node) if node.exists() else shutil.which("node") or "node", str(target)]
    return [path]


class Windows(OS):
    name = "windows"

    # ---- 文件锁
    def try_lock(self, path: Path):
        import msvcrt
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path, "a+b")
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            f.close()
            return None

    # ---- 进程
    def argv(self, cmd: list[str]) -> list[str]:
        found = shutil.which(cmd[0])
        if found and not Path(found).suffix and Path(found + ".cmd").exists():      # npm 还会放一个同名的 sh 脚本，Windows 启动不了
            found += ".cmd"
        return [*(unshim(found) if found else cmd[:1]), *cmd[1:]]

    def popen_args(self) -> dict:
        return {"creationflags": NEW_GROUP}

    def kill_tree(self, pid: int) -> None:
        _run(["taskkill", "/PID", str(pid), "/T", "/F"])

    def started_at(self, pid: int) -> float | None:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)
        k.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
        k.GetProcessTimes.argtypes = (w.HANDLE, *[ctypes.POINTER(w.FILETIME)] * 4)
        k.CloseHandle.argtypes = (w.HANDLE,)
        h = k.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            code, t = w.DWORD(), [w.FILETIME() for _ in range(4)]
            if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:      # 259 = 还在运行
                return None
            if not k.GetProcessTimes(h, *map(ctypes.byref, t)):
                return None
            return ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600
        finally:
            k.CloseHandle(h)

    # ---- 打开
    def open_terminal(self, argv: list[str], cwd: Path) -> str:
        """装了 Windows Terminal 就在最近用过的窗口里开新标签，否则开一个新的控制台窗口。"""
        env, argv = clean_env(), self.argv(argv)
        if wt := shutil.which("wt"):
            try:
                if subprocess.run([wt, "-w", "0", "new-tab", "-d", str(cwd), "--", *argv], env=env, capture_output=True, timeout=30).returncode == 0:
                    return "Windows Terminal 的新标签"
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            subprocess.Popen(argv, cwd=cwd, env=env, creationflags=NEW_CONSOLE)
            return "新的控制台窗口"
        except OSError:
            return ""

    def open_url(self, url: str) -> bool:
        try:
            os.startfile(url)
            return True
        except OSError:
            return False

    def shell_line(self, argv: list[str], cwd: Path) -> str:
        q = lambda s: s if re.fullmatch(r"[\w./:\\-]+", s) else "'" + s.replace("'", "''") + "'"
        return f"cd {q(str(cwd))}; {' '.join(map(q, argv))}"

    # ---- 环境
    @staticmethod
    def bash() -> str:
        """Git for Windows 自带的 bash；后台会话的命令和权限清单都按它来。"""
        git = shutil.which("git")
        guess = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", ""),
                 *([str(d / "bin" / "bash.exe") for d in list(Path(git).resolve().parents)[1:4]] if git else []),
                 *(os.path.join(os.environ.get(v) or "", s) for v, s in (("ProgramFiles", r"Git\bin\bash.exe"), ("LOCALAPPDATA", r"Programs\Git\bin\bash.exe")))]
        return next((g for g in guess if g and Path(g).is_file()), "")

    def checks(self) -> dict[str, dict]:
        b = self.bash()
        return {"Git Bash": {"ok": bool(b), "info": b or "没装 Git for Windows：winget install --id Git.Git -e，或从 git-scm.com 下载，装完重开 Claude Code"}}

    # ---- 任务计划程序
    @staticmethod
    def label(job: str) -> str:
        """默认数据目录用固定名字；另设了 FOREMAN_HOME 的带后缀，互不影响。"""
        h = config.home()
        tag = "" if h == Path("~/.foreman").expanduser() else "-" + hashlib.sha1(str(h).encode()).hexdigest()[:6]
        return f"foreman{tag}-{job}"

    @staticmethod
    def _file(job: str) -> Path:
        return config.home() / "state" / f"task-{job}.xml"

    @staticmethod
    def sid() -> str:
        m = re.search(r"S-1-[\d-]+", _run(["whoami", "/user", "/fo", "csv", "/nh"]).stdout)
        if not m:
            raise RuntimeError("读不到当前用户的 SID，没法登记定时任务")
        return m.group()

    @staticmethod
    def xml(job: str, args: list[str], sid: str) -> str:
        return TASK.format(job=escape(job), sid=sid, command=escape(args[0]), arguments=escape(subprocess.list2cmdline(args[1:])),
                           cwd=escape(str(config.home())))

    def schedule(self, jobs: dict[str, list[str]]) -> None:
        sid = self.sid()
        state = config.home() / "state"
        state.mkdir(parents=True, exist_ok=True)
        # 任务计划程序拿到的是登录时的 PATH；用版本管理工具装的 node、claude 只在用户的命令行里有
        (state / "task-path.txt").write_text(os.environ.get("PATH", ""), "utf-8")
        for job, args in jobs.items():
            f = self._file(job)
            f.write_text(self.xml(job, args, sid), "utf-16")
            r = _run(["schtasks", "/Create", "/TN", self.label(job), "/XML", str(f), "/F"])
            if r.returncode:
                f.unlink()
                raise RuntimeError(f"注册定时任务失败：{(r.stderr or r.stdout).strip()}")

    def schedule_current(self, jobs: dict[str, list[str]]) -> bool:
        sid = self.sid()
        return all(self._file(j).exists() and self._file(j).read_text("utf-16") == self.xml(j, a, sid) for j, a in jobs.items())

    def unschedule(self) -> None:
        for job in ("poll", "collect"):
            _run(["schtasks", "/Delete", "/TN", self.label(job), "/F"])
            self._file(job).unlink(missing_ok=True)

    def schedule_status(self) -> dict[str, bool]:
        return {job: _run(["schtasks", "/Query", "/TN", self.label(job)]).returncode == 0 for job in ("poll", "collect")}
