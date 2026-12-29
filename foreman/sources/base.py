"""信息源接口：一份说明 + 一个 collect()，把材料写成当天目录里的 Markdown。单个来源失败不影响其他来源。"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .. import lark
from ..util import write


@dataclass
class Ctx:
    start: datetime                 # 这个来源上次取到哪（各来源分别记，失败的下次会补上）
    now: datetime
    day: Path                       # 当天材料目录
    cfg: dict                       # 全部配置
    opts: dict                      # 这个来源自己的选项
    agent: object
    shared: dict = field(default_factory=dict)      # 来源之间传数据，如聊天消息给附件用
    deadline: float = float("inf")

    def lark(self, args: list[str], cwd: Path | None = None) -> dict:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise lark.Transient("超过这个来源的时间上限")
        return lark.call(args, cwd=cwd, timeout=left)

    def need(self, args: list[str], what: str) -> dict:
        out = self.lark(args)
        if not out.get("ok"):
            raise (lark.Transient if out.get("transient") else RuntimeError)(f"{what}失败：{(out.get('error') or {}).get('message') or out.get('error')}")
        return out.get("data") or {}

    def write(self, name: str, text: str) -> None:
        write(self.day / name, text)

    def me(self) -> str:
        """当前飞书用户的 open_id，用来认出「你发的消息」。"""
        if "me" not in self.shared:
            d = self.need(["contact", "+get-user"], "读取当前用户")
            self.shared["me"] = (d.get("user") or d)["open_id"]
        return self.shared["me"]


class Source:
    name = ""
    title = ""
    desc = ""                       # 向导里给人看的一句话
    material = ""                   # 提示词里告诉模型这份材料是什么、怎么用
    scopes: tuple[str, ...] = ()    # 需要的飞书权限
    needs: tuple[str, ...] = ()     # 依赖的其他来源（要先取）
    default = True
    ask = ""                        # 默认关、但要单独问一次用户要不要开的：写清会读什么
    timeout = 600

    def about(self, opts: dict) -> str:
        """放进提示词的材料说明；要带上用户自己的设置时覆盖它。"""
        return self.material

    def collect(self, ctx: Ctx) -> str:
        """返回一句统计，如「120 条」。"""
        raise NotImplementedError


def iso(t: datetime) -> str:
    return t.astimezone().isoformat(timespec="seconds")


def git(repo: str, *args: str) -> str:
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r.stdout if r.returncode == 0 else f"（失败：{r.stderr.strip()[:200]}）\n"
