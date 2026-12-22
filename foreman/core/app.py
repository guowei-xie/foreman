"""把配置、看板、通知、Agent、系统层装在一起；状态文件也在这里读写。"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from .. import agents, boards, config, notify, osal
from ..agents.base import Agent, Caps
from ..notify.base import Note
from ..util import log
from . import perms, results
from .clock import QuietNotifier


class Stopped(Exception):
    """用户要求停下来接管。"""


class App:
    def __init__(self, cfg: dict | None = None, *, board=None, notifier=None, agent: Agent | None = None, os_=None):
        self.cfg = cfg or config.load()
        self.home = config.home()
        self.os = os_ or osal.current()
        self.agent = agent or agents.get(self.cfg)
        self.board = board or boards.get(self.cfg)
        self.notifier = QuietNotifier(notifier or notify.get(self.cfg, self.board), self.cfg)

    # ---- 每张卡一个状态文件：接管命令改 A 卡时，不会和正在处理 B 卡的后台互相覆盖
    def _sf(self, cid: str) -> Path:
        if not re.fullmatch(r"[\w-]+", cid):
            raise ValueError(f"卡片 ID 不合法：{cid}")
        return self.home / "state" / "cards" / f"{cid}.json"

    def state(self, cid: str) -> dict:
        return config.read_json(self._sf(cid), {})

    def save(self, cid: str, st: dict) -> None:
        config.write_json(self._sf(cid), st)

    def states(self) -> dict[str, dict]:
        return {f.stem: config.read_json(f, {}) for f in (self.home / "state" / "cards").glob("*.json")}

    def card_lock(self, cid: str):
        self._sf(cid)
        return self.os.try_lock(self.home / "state" / "locks" / f"{cid}.lock")

    def poll_lock(self, wait: float = 0):
        p = self.home / "state" / "poll.lock"
        return self.os.lock(p, wait) if wait else self.os.try_lock(p)

    # ---- 目录：所有卡片会话的工作目录统一，桌面端里归在同一个项目下
    @property
    def project(self) -> Path:
        return self.home / "cards"

    def work(self, cid: str, st: dict) -> Path:
        """卡片的文件目录；从旧版迁来的卡沿用原目录。"""
        return Path(st["dir"]) if st.get("dir") else self.project / cid

    def cwd(self, st: dict) -> Path:
        return Path(st["cwd"]) if st.get("cwd") else self.project

    def notify(self, **kw) -> bool:
        return self.notifier.send(Note(**kw))

    # ---- 跑会话
    def running_file(self, cid: str) -> Path:
        return self.home / "state" / "running" / f"{cid}.json"

    def ask(self, prompt: str, caps: Caps, cwd: Path, kind: str, *, resume: str | None = None, session: str | None = None,
            name: str | None = None, raw_dir: Path | None = None, cid: str | None = None) -> dict:
        """跑会话并取出格式完整的结果；没有就在原会话追问一次，仍没有则报错并存下原始输出。"""
        cwd.mkdir(parents=True, exist_ok=True)
        session = session or resume or str(uuid.uuid4())
        system = perms.boundary(self.cfg)

        def go(p, res, nm):
            try:
                r = self.agent.run(p, caps, cwd, session=session, resume=res, name=nm, system=system, timeout=self.cfg["timeout"],
                                   on_start=(lambda pid: config.write_json(self.running_file(cid), {"pid": pid, "at": time.time()})) if cid else None)
            except Exception:
                self._check_stop(cid)
                raise
            finally:
                if cid:
                    self.running_file(cid).unlink(missing_ok=True)
            self._check_stop(cid)
            for d in r.denials:
                log(f"权限拒绝 session={r.session[:8]} {d}")
            return r

        first = go(prompt, resume, name)
        texts, cmds, sid = first.texts, first.commands, first.session or session
        got = results.pick(texts, kind)
        if got is None:
            log(f"session={sid[:8]} 没按格式输出，追问一次")
            session = sid
            again = go("你刚才的输出不符合约定格式，程序读不出来。不要重做任何工作、不要再调用工具，"
                       f"把本该交付的完整内容原样重新输出一遍，格式：{results.HINT[kind]}（标记各占一行）。", sid, None)
            got, texts, cmds = results.pick(again.texts, kind), texts + again.texts, cmds + again.commands
        if got is None:
            raw = (raw_dir or cwd) / f"原始输出_{kind}_{datetime.now():%m%d_%H%M%S}.txt"
            raw.parent.mkdir(parents=True, exist_ok=True)
            raw.write_text("\n\n----\n\n".join(texts), "utf-8")
            raise RuntimeError(f"会话跑完了，但没给出格式完整的结果（追问过一次）。原始输出：{raw}")
        docs = [t for c, out in cmds if c.startswith("lark-cli docs +create") for t in re.findall(r"/docx/([A-Za-z0-9]{20,})", out)]
        return {"result": got, "session": sid, "docs": list(dict.fromkeys(docs))}

    def stop_file(self, cid: str) -> Path:
        return self.home / "state" / "stop" / cid

    def _check_stop(self, cid: str | None) -> None:
        if cid and self.stop_file(cid).exists():
            raise Stopped()
