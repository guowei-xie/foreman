"""产物的可读性：默认展开的篇幅、通知里的速读版。"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from ..util import clip

NAMES = ("产物.html", "产物.md")
TODO = re.compile(r"\**要你做\**\s*[:：]\s*\**\s*(.+)")
ROWS, COLS = 6, 4                                     # 手机上一眼能看完的表
VOID = {"br", "img", "hr", "meta", "link", "input", "col", "wbr", "source", "area", "base", "embed", "track"}


def main_file(work: Path) -> Path | None:
    return next((work / n for n in NAMES if (work / n).exists()), None)


class _Visible(HTMLParser):
    """只留打开页面就能看到的字：折叠块只算标题，样式、脚本和图里的文字不算。"""
    def __init__(self):
        super().__init__()
        self.stack, self.text = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append("folded" if tag == "details" and "open" not in dict(attrs) else tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i] == tag or (tag == "details" and self.stack[i] == "folded"):
                del self.stack[i:]
                break

    def handle_data(self, data):
        s = self.stack
        if {"style", "script", "title", "svg", "template"} & set(s):
            return
        folds = [i for i, t in enumerate(s) if t == "folded"]
        if not folds or (len(folds) == 1 and s[folds[0] + 1:folds[0] + 2] == ["summary"]):
            self.text.append(data)


def visible(page: str) -> int:
    """默认展开的部分有多少字（不算空白）。"""
    p = _Visible()
    p.feed(page)
    p.close()
    return len(re.sub(r"\s", "", "".join(p.text)))


def digest(summary: str) -> dict:
    """把交付摘要拆成通知的几块：结论 / 要你做 / 关键小表 / 其余要点。没按格式写也不丢内容，都进「其余」。"""
    out = {"head": "", "todo": [], "table": [], "rest": []}
    for line in (l.strip() for l in summary.splitlines()):
        bare = line.lstrip("-•· ").strip()
        if not bare:
            continue
        if line.startswith("|") and line.endswith("|"):
            cells = [c.strip().replace("**", "") for c in line.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                out["table"].append(cells)
        elif m := TODO.match(bare):
            out["todo"].append(m[1].strip())
        elif not out["head"]:
            out["head"] = bare
        else:
            out["rest"].append(bare)
    return out


def plain(summary: str) -> str:
    """看板的文字列不显示表格，改成一行一条。"""
    rows = []
    for line in summary.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            if re.fullmatch(r"[|:\-\s]+", s):
                continue
            line = "- " + "｜".join(c.strip() for c in s.strip("|").split("|"))
        rows.append(line)
    return "\n".join(rows)


def note(summary: str, brief: bool) -> dict:
    """通知里和产物内容有关的字段。brief：只发一句结论。"""
    d = digest(summary)
    if brief:
        return {"body": clip(d["head"], 150)}
    width = min(COLS, max(map(len, d["table"]), default=0))
    table = [[clip(c, 40) for c in (r + [""] * width)[:width]] for r in d["table"][:ROWS + 1]]
    return {"body": clip(d["head"], 200), "focus": "**❗ 要你做**\n" + "\n".join(f"- {clip(t, 120)}" for t in d["todo"][:5]) if d["todo"] else "",
            "table": table if len(table) > 1 else [], "fold": "\n".join(f"- {clip(r, 200)}" for r in d["rest"][:10])}
