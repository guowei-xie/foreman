"""到点判断和免打扰。定时任务每分钟进来一次，绝大多数时候看一眼就退出，所以这里不碰看板和 Agent。"""
from __future__ import annotations

import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

from .. import config, rhythm
from ..notify.base import Note, Notifier
from ..util import log

KEEP_SECONDS = 3 * 86400


def _f(name: str) -> Path:
    return config.home() / "state" / name


def reset(now: datetime | None = None) -> None:
    config.write_json(_f("checked.json"), {"at": (now or datetime.now()).isoformat()})


def due_briefs(cfg: dict, now: datetime | None = None) -> list[tuple[datetime, dict]]:
    """到点的简报。先记下「查到这里了」再返回：中途被杀也不会反复重跑同一份。"""
    now = now or datetime.now()
    last = config.read_json(_f("checked.json"), {}).get("at")
    reset(now)
    if not last:
        return []
    got = rhythm.due(cfg["rhythm"], datetime.fromisoformat(last), now)
    missed = len(rhythm.occurrences(cfg["rhythm"], datetime.fromisoformat(last), now)) - len(got)
    if missed > 0:
        log(f"电脑睡眠或关机期间错过 {missed} 份简报，不再逐份补（内容会并进下一份）")
    return got


def health() -> tuple[bool, str]:
    last = config.read_json(_f("checked.json"), {}).get("at")
    if not last:
        return False, "还没有检查过，重新运行 foreman setup schedule"
    ago = datetime.now() - datetime.fromisoformat(last)
    return ago < timedelta(minutes=60), f"上次检查在 {int(ago.total_seconds() // 60)} 分钟前"      # 正在出简报时会停一会儿


def poll_due(cfg: dict, now: float | None = None) -> bool:
    now = now or time.time()
    if rhythm.quiet(cfg["rhythm"], datetime.fromtimestamp(now)):
        return False
    last = config.read_json(_f("polled.json"), {}).get("at", 0)
    if 0 <= now - last < cfg["poll_seconds"] - 10:    # 每分钟触发会有几秒误差
        return False
    config.write_json(_f("polled.json"), {"at": now})
    return True


class QuietNotifier(Notifier):
    """免打扰时先存着，结束后由 flush 发出。存下就算送达。"""

    def __init__(self, inner: Notifier, cfg: dict):
        self.inner, self.cfg = inner, cfg

    def send(self, note: Note, now: bool = False) -> bool:
        if now or not rhythm.quiet(self.cfg["rhythm"], datetime.now()):
            return self.inner.send(note)
        t = time.time_ns()
        while (_f("outbox") / f"{t}.json").exists():  # Windows 的时钟不够细，同一瞬间的两条不能互相盖掉
            t += 1
        config.write_json(_f("outbox") / f"{t}.json", asdict(note), private=True)
        log(f"免打扰时段，通知稍后再发：{note.title}")
        return True

    def flush(self) -> int:
        n = 0
        if rhythm.quiet(self.cfg["rhythm"], datetime.now()):
            return 0
        for f in sorted(_f("outbox").glob("*.json")):
            if self.inner.send(Note(**config.read_json(f, {}))):
                n += 1
            elif time.time() - int(f.stem) / 1e9 < KEEP_SECONDS:
                break                                 # 发不出去就留着，下一分钟再试
            f.unlink()
        return n
