"""「用户指定的表格」类来源共用的部分：逐张读取、和上次对比、控制篇幅。"""
from __future__ import annotations

from pathlib import Path

from .. import config, lark
from ..util import clip, log, redact
from .base import Ctx, Source

MAX_ROWS = 5000
ROWS_CHARS, DIFF_CHARS, CELL = 40_000, 20_000, 800   # 每张表：现有内容、变化的篇幅上限；单个单元格的上限


def need(args: list[str], what: str) -> dict:
    """接入时用（采集时用 ctx.need）。"""
    out = lark.call(args)
    if not out.get("ok"):
        raise RuntimeError(f"{what}失败：{(out.get('error') or {}).get('message') or out.get('error')}")
    return out.get("data") or {}


def mask(col: str, v: str) -> str:
    """连着列名一起脱敏：列名是「密码」时，光看值认不出来。"""
    head = f"{col}："
    s = redact(head + v)
    return s[len(head):] if s.startswith(head) else redact(v)


def change(a: str | None, b: str | None) -> str:
    show = lambda v: clip(" ".join((v or "").split()), 200) or "（空）"
    return f"{show(a)} → {show(b)}"


def fit(blocks: list[str], limit: int, what: str) -> list[str]:
    """按顺序放到篇幅上限为止，写明省略了多少。"""
    out, used = [], 0
    for i, b in enumerate(blocks):
        used += len(b) + 1
        if used > limit and out:
            return [*out, f"（篇幅有限，还有 {len(blocks) - i} {what}没有列出）"]
        out.append(b)
    return out


class TableSource(Source):
    default = False                 # 要先指定读哪张
    unit = "条"

    def collect(self, ctx: Ctx) -> str:
        tables = ctx.opts.get("tables") or []
        if not tables:
            raise RuntimeError(f"还没有指定{self.title}")
        total, moved, bad = 0, 0, []
        for i, t in enumerate(tables, 1):
            try:
                text, n, m = self.one(ctx, t)
                ctx.write(f"{self.title}/{i}.md", text)
                total, moved = total + n, moved + m
            except Exception as e:
                if len(tables) == 1:
                    raise
                log(f"{self.title}「{t['name']}」没取到：{e}")
                bad.append((t["name"], e))
        if len(bad) == len(tables):
            raise (lark.Transient if any(isinstance(e, lark.Transient) for _, e in bad) else RuntimeError)("；".join(f"{n}：{e}" for n, e in bad))
        return f"{len(tables) - len(bad)} 张表 {total} {self.unit}，{moved} {self.unit}有变化" + (f"（没取到：{'、'.join(n for n, _ in bad)}）" if bad else "")

    def one(self, ctx: Ctx, t: dict) -> tuple[str, int, int]:
        """读一张：（材料正文, 现有多少, 变了多少）。"""
        raise NotImplementedError

    def last(self, key: str) -> dict | None:
        return config.read_json(self._snap(key), None)

    def keep(self, ctx: Ctx, key: str, data: dict) -> None:
        """记下这次的快照。简报真的出来了才换掉上次的，否则这次的变化会丢。"""
        ctx.shared.setdefault("commit", []).append(lambda: config.write_json(self._snap(key), {"at": ctx.now.isoformat(), **data}, private=True))

    def _snap(self, key: str) -> Path:
        return config.home() / "state" / self.name / f"{key}.json"
