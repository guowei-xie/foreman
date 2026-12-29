"""直接执行：新建议出完 plan 就做，不等你拖。结果和简报合成一条发。

和拖卡走的是同一套流程、同一份权限清单，只是少了批准这一步，通知先收着写进简报。
改代码的、疑似重复的、用到邮件的（外部的人也能发进来）不直接做，仍等你拖。简报最多等 WAIT 秒，没做完的继续做，做完单独通知。
"""
from __future__ import annotations

import copy
import threading
import time

from ..boards.base import LANE_SUGGEST
from ..notify.base import Note, Notifier
from ..util import log
from . import flow, ledger
from .app import App

WAIT, WORKERS = 1800, 2


class Inbox(Notifier):
    """一张卡的通知：简报还没封口就先收下，封口后直接发。"""
    def __init__(self, inner: Notifier):
        self.inner, self.lock, self.note, self.sealed = inner, threading.Lock(), None, False

    def send(self, note: Note, now: bool = False) -> bool:
        with self.lock:
            if not self.sealed:
                self.note = note
                return True
        return self.inner.send(note)

    def seal(self) -> Note | None:
        with self.lock:
            self.sealed = True
            return self.note


class Jobs:
    def __init__(self):
        self.rows, self.box, self.auto, self.plans, self.threads = {}, {}, set(), {}, []
        self.todo, self.busy, self.cv, self.shown, self.end = [], set(), threading.Condition(), False, 0.0

    def start(self, app: App, new: list[dict]) -> None:
        """开始做，不等结果。new：简报里的新建议，结果之后写回每一条。"""
        self.end = time.monotonic() + WAIT
        self.app, self.rows = app, {x["id"]: x for x in new}
        known, cards = ledger.load()["cards"], {c["id"]: c for c in app.board.read()}
        live = lambda k: k in cards and not cards[k]["搁置/归档"]
        for cid in self.rows:
            c = cards.get(cid)
            if c and c.get("状态") == LANE_SUGGEST and not self.rows[cid].get("mail") and not flow.is_code(c) and not any(map(live, (known.get(cid) or {}).get("重复") or [])):
                self.auto.add(cid)
            self.box[cid] = Inbox(app.notifier)
        self.deps = {cid: set((known.get(cid) or {}).get("依赖") or []) & self.auto for cid in self.rows}
        self.todo = list(self.rows)
        self.threads = [threading.Thread(target=self._work, daemon=True) for _ in range(min(WORKERS, len(self.todo)))]
        for t in self.threads:
            t.start()

    def _next(self) -> str | None:
        """下一张：要用到同批另一张的结果的，等那张做完。"""
        with self.cv:
            while self.todo:
                cid = next((c for c in self.todo if not self.deps[c] & ({*self.todo, *self.busy} - {c})), None)
                if not cid and not self.busy:         # 互相依赖：按顺序来
                    cid = self.todo[0]
                if cid:
                    self.todo.remove(cid)
                    self.busy.add(cid)
                    return cid
                self.cv.wait()
        return None

    def _work(self) -> None:
        while cid := self._next():
            try:
                app = copy.copy(self.app)
                app.notifier = self.box[cid]
                if not (cid in self.auto and flow.auto(app, cid)) and app.cfg["preplan"]:
                    self.plans[cid] = flow.preplan(app, cid)
            except Exception as e:
                log(f"{cid} 直接执行失败：{type(e).__name__} {e}")
            finally:
                with self.cv:
                    self.busy.discard(cid)
                    self.cv.notify_all()

    def wait(self) -> None:
        """等到做完或到时间，把结果写回简报的各条建议。"""
        for t in self.threads:
            t.join(max(0, self.end - time.monotonic()))
        for cid, x in self.rows.items():
            with self.cv:
                going = cid in self.auto and (cid in self.todo or cid in self.busy)
            if n := self.box[cid].seal():
                x["run"] = {"kind": n.kind, "结论": n.body, "要点": n.focus, "链接": n.link}
            elif going:
                x["run"] = {"kind": "doing"}
            elif self.plans.get(cid):
                x["plan"] = self.plans[cid]

    def close(self) -> None:
        """简报没发成的，结果逐条补发；还没做完的等它做完，免得进程退出把它打断。"""
        for b in self.box.values():
            if (n := b.seal()) and not self.shown:
                b.inner.send(n)
        for t in self.threads:
            t.join()
