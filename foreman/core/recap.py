"""回顾：用本机存着的往期简报和看板现状，汇总最近几天。不重新采集，也不改看板。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from .. import config, rhythm
from ..agents.base import Caps
from ..boards.base import LANE_DONE
from ..notify.base import Note
from ..prompts import fill
from ..util import clip, redact, tidy, write
from . import brief, learn
from .app import App

HEADS = {"done": "✅ 做完了", "open": "⏳ 还没收尾", "next": "👉 接下来建议先做"}


def once(app: App, entry: dict, *, dry: bool = False, now_: bool = False) -> Note:
    now, days = datetime.now().replace(microsecond=0), entry.get("days", 7)
    cut, c = f"{now - timedelta(days=days - 1):%Y-%m-%d}", rhythm.content(app.cfg["brief"], entry)
    past = [(d.name, d / "简报.md") for d in sorted((app.home / "data").glob("????-??-??*")) if d.name[:10] >= cut and "_预览" not in d.name and "_回顾" not in d.name]
    past = [(n, f.read_text("utf-8")) for n, f in past if f.exists()]
    day = app.home / "data" / f"{now:%Y-%m-%d}_回顾{'_预览' if dry else ''}_{now:%H%M%S}"
    day.mkdir(parents=True)
    write(day / "往期简报.md", "\n\n".join(f"<!-- {n} -->\n{t}" for n, t in past) or "（这段时间没有简报）")
    cards = learn.others(app.board.read())
    config.write_json(day / "看板卡片.json", [
        {"id": x["id"], "标题": x["标题"], "状态": x.get("状态"), "进度": x.get("进度"), "生成日期": x.get("生成日期"), "完成时间": x.get("完成时间"),
         "搁置": x["搁置/归档"] and x.get("状态") != LANE_DONE, "最新进展": (x.get("最新进展") or "")[:300]} for x in cards])
    p = app.cfg["profile"]
    prompt = fill("recap", days=days, start=cut, end=f"{now:%Y-%m-%d %H:%M}", profile="；".join(x for x in (p["role"], p["duties"]) if x) or "（没有填写）",
                  ignore="\n".join(f"- {r}" for r in app.cfg["ignore_rules"]) or "- （无）", preference=c["preference"].strip() or "（无）")
    res = json.loads(app.ask(prompt, Caps(), day, "json")["result"])
    ids, n = {x["id"] for x in cards}, brief.WHY[c["detail"]]

    def row(x: dict) -> str:
        url, why = app.board.url(x["id"]) if x.get("id") in ids else "", clip(tidy(x.get("说明") or "").replace("\n", " "), n) if n else ""
        return redact((f"[{x['标题']}]({url})" if url else x["标题"]) + (f"　<font color='grey'>{why}</font>" if why else ""))
    secs = [(h, [row(x) for x in res[k] if x.get("标题")]) for k, h in HEADS.items() if res.get(k)]
    note = Note(title=brief.title(entry, now), sub=f"{cut[5:]} ~ {now:%m-%d}", body=redact(clip(tidy(res.get("overview") or ""), 200)) or "这段时间没有可回顾的内容。",
                sections=[s for s in secs if s[1]])
    write(day / "简报.md", brief.as_text(note))
    if not dry and (note.sections or entry.get("empty") != "skip"):
        app.notifier.send(note, now=now_)
    return note
