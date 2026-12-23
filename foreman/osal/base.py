"""操作系统差异都收在这里：定时任务、文件锁、进程、打开终端。"""
from __future__ import annotations

import shlex
import time
from pathlib import Path


class OS:
    name = "base"

    def try_lock(self, path: Path):
        """拿到返回句柄（close() 即释放），拿不到返回 None。进程退出时系统自动释放。"""
        raise NotImplementedError

    def lock(self, path: Path, wait: float):
        end = time.monotonic() + wait
        while (h := self.try_lock(path)) is None:
            if time.monotonic() >= end:
                raise RuntimeError(f"等待 {path.name} 释放超时（{int(wait / 60)} 分钟）")
            time.sleep(min(5, max(0.05, wait / 100)))
        return h

    def argv(self, cmd: list[str]) -> list[str]:
        """换成能直接启动、参数原样传到的写法。"""
        return cmd

    def popen_args(self) -> dict:
        """让子进程自成一组，方便整组停止。"""
        raise NotImplementedError

    def kill_tree(self, pid: int) -> None:
        raise NotImplementedError

    def started_at(self, pid: int) -> float | None:
        """进程启动时间（时间戳）；进程不在则 None。用来识别 pid 被复用。"""
        raise NotImplementedError

    def open_terminal(self, argv: list[str], cwd: Path) -> str:
        """返回开在了哪里（给人看），没开成返回空串。"""
        raise NotImplementedError

    def shell_line(self, argv: list[str], cwd: Path) -> str:
        """给人粘贴到终端里的一行命令。"""
        return f"cd {shlex.quote(str(cwd))} && {shlex.join(argv)}"

    def checks(self) -> dict[str, dict]:
        """这个系统上额外需要的东西：{名称: {ok, info}}。"""
        return {}

    def open_url(self, url: str) -> bool:
        raise NotImplementedError

    def schedule(self, jobs: dict[str, list[str]]) -> None:
        """每项任务每分钟运行一次（上一次没结束就不重复启动）；到没到点由任务自己判断。"""
        raise NotImplementedError

    def unschedule(self) -> None:
        raise NotImplementedError

    def schedule_current(self, jobs: dict[str, list[str]]) -> bool:
        """系统里登记的和现在要的是否一致；升级后靠它发现旧的登记方式。"""
        raise NotImplementedError

    def schedule_status(self) -> dict[str, bool]:
        raise NotImplementedError
