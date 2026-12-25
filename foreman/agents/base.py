"""Agent 适配器接口。核心只描述「需要什么能力」（Caps），由适配器翻译成各家的启动参数。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable


@dataclass
class Caps:
    """这一轮允许做的事；没列出的一律拒绝。"""
    web: bool = False                                    # 联网搜索
    commands: list[str] = field(default_factory=list)    # 允许的命令前缀
    deny: list[str] = field(default_factory=list)        # 明确禁止的命令前缀（优先于 commands）
    read_dirs: list[Path] = field(default_factory=list)  # 除工作目录外，命令可以读的目录
    write_dirs: list[Path] = field(default_factory=list) # 可以写文件的目录；空 = 只读


@dataclass
class Reply:
    texts: list[str]                                     # 主会话里的每条回复，按先后
    session: str
    denials: list[str] = field(default_factory=list)     # 被拒绝的操作
    commands: list[tuple[str, str]] = field(default_factory=list)   # 跑过的命令和输出


@dataclass
class LocalSession:
    project: str
    session: str
    start: str
    end: str
    text: str


class Agent:
    name = "base"
    enforces_caps = False        # 能不能在程序层面限制权限；不能的只允许出 plan，不允许执行

    def run(self, prompt: str, caps: Caps, cwd: Path, *, session: str, resume: str | None = None, name: str | None = None,
            system: str = "", timeout: int = 1800, on_start: Callable[[int], None] | None = None) -> Reply:
        """跑一轮。session 是这一轮要用的会话 ID：resume 为空 = 新建；resume 与它相同 = 续接；不同 = 从 resume 分出新会话。"""
        raise NotImplementedError

    def occupied(self) -> dict[str, str]:
        """正被人打开的会话：{会话 ID: 在哪打开}。"""
        return {}

    def open_session(self, session: str, cwd: Path, where: str) -> str:
        """where: terminal / desktop。返回开在了哪里（给人看），打不开返回空串。"""
        return ""

    def manual_open(self, session: str, cwd: Path) -> str:
        """给人看的手动打开方法。"""
        raise NotImplementedError

    def host(self) -> str:
        """当前命令是在哪里跑的：terminal / desktop。"""
        return "terminal"

    def history(self, since: datetime, skip: Callable[[Path], bool]) -> list[LocalSession]:
        return []

    def memories(self, since: datetime, skip: Callable[[Path], bool]) -> list[tuple[str, str, list[tuple[str, str]]]]:
        """[(项目, 索引全文, [(文件名, 近期改过的全文)])]"""
        return []

    def refresh_plugin(self) -> Path:
        """联网取一次最新的发布内容，返回它在本机的目录（里面有 .claude-plugin/plugin.json 和 CHANGELOG.md）。不改已装的插件。"""
        raise NotImplementedError

    def update_plugin(self) -> Path:
        """把已装的插件更新到最新，返回新版的安装目录。"""
        raise NotImplementedError

    def check(self) -> str:
        """可用就返回版本说明，否则抛错。"""
        raise NotImplementedError
