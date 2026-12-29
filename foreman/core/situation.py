"""近期情况：这几天的局面（谁不在、什么不能动、集中做什么），每条都有截止日期，过了自动失效。

你说的直接生效；从材料里发现的先放一张「近期情况」卡，拖了才生效，搁置就是不要。存在 state/situation.json。
  text()       提炼简报、出方案、执行的提示词用。
  propose()    简报时调用：放一张卡；上一张还没处理就不再放。
  on_arrive()  卡片被拖进「交给 agent」：直接拖 = 都记下；写了反馈 = 按你的意思改完再存。
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from .. import config
from ..agents.base import Caps
from ..boards.base import LANE_AGENT, LANE_DONE, LANE_SUGGEST, P_REVISE, TYPES
from ..prompts import fill
from ..util import clip, log, redact
from .app import App

MAX_ITEMS, MAX_NEW, MAX_CHARS = 15, 3, 80            # 最多同时生效几条 / 每次最多提议几条 / 每条多少字
DEFAULT_DAYS, MAX_DAYS, MAX_FOUND_DAYS = 3, 30, 14   # 没说到哪天 / 你说的最长 / 自动发现的最长
KEEP_DAYS = 30                                       # 你不要的记多久，免得反复提
YOU, FOUND = "你说的", "从材料里发现的"
HOW = "➡️ 都对：直接拖到「交给 agent」；要改或只要其中几条：写「我的反馈」再拖，例如「只要第 1 条，到周五」；都不要：勾「搁置/归档」。"
HOW_KEPT = "➡️ 变了：写「我的反馈」再拖到「交给 agent」，例如「第 1 条延到下周三」「全部撤销」。"


# ---------------------------------------------------------------- 存取
def load() -> dict:
    """items：记下的情况（含已过期、还没清掉的）；proposals：{卡片 id: {items, date, adopted}}。"""
    return {"next": 1, "items": [], "proposals": {}, **config.read_json(config.home() / "state" / "situation.json", {})}


@contextmanager
def _edit(app: App):
    lock = app.os.lock(app.home / "state" / "situation.lock", 60)
    try:
        d = load()
        d["items"] = active(d=d)
        yield d
        config.write_json(app.home / "state" / "situation.json", d)
    finally:
        lock.close()


def mine(cid: str) -> bool:
    return cid in load()["proposals"]


def active(today: date | None = None, d: dict | None = None) -> list[dict]:
    """没过期的；截止当天仍然有效。"""
    t = f"{today or date.today():%Y-%m-%d}"
    return [x for x in (d or load())["items"] if x["截止"] >= t]


def text() -> str:
    return "\n".join(f"- {x['内容']}（到 {x['截止']}）" for x in active())


def background() -> str:
    """出方案、执行时用。"""
    t = text()
    return f"\n用户这几天的情况（只在和这件事有关或有冲突时考虑，无关就不用提；不放宽任何权限）：\n{t}\n" if t else ""


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        return None


def _room(items: list[dict]) -> list[dict]:
    """超过上限时先去掉自动发现的里最早到期的；都是你说的就不替你删。"""
    while len(items) > MAX_ITEMS:
        found = [x for x in items if x["来源"] == FOUND]
        if not found:
            raise RuntimeError(f"近期情况最多 {MAX_ITEMS} 条，已经满了；先删掉几条再加")
        items.remove(min(found, key=lambda x: x["截止"]))
    return items


def _put(d: dict, rows: list[dict], source: str, cid: str = "") -> None:
    for x in rows:
        d["items"].append({"id": f"s{d['next']}", "内容": x["内容"], "截止": x["截止"], "来源": source, "日期": f"{date.today():%Y-%m-%d}", "卡片": cid})
        d["next"] += 1
    d["items"] = _room(d["items"])


def add(app: App, content: str, until: str = "") -> dict:
    today, content = date.today(), redact(" ".join(content.split()))
    end = _date(until) if until else today + timedelta(days=DEFAULT_DAYS)
    if not content or len(content) > MAX_CHARS:
        raise ValueError(f"情况要写成一句话，{MAX_CHARS} 字以内")
    if not end:
        raise ValueError(f"日期要写成 2026-01-15：{until}")
    if not today <= end <= today + timedelta(days=MAX_DAYS):
        raise ValueError(f"截止日期要在今天到 {today + timedelta(days=MAX_DAYS)} 之间；长期有效的请写进偏好")
    with _edit(app) as d:
        d["items"] = [x for x in d["items"] if x["内容"] != content]
        _put(d, [{"内容": content, "截止": f"{end}"}], YOU)
        return d["items"][-1]


def drop(app: App, sid: str) -> str:
    with _edit(app) as d:
        hit = next((x for x in d["items"] if x["id"] == sid), None)
        if not hit:
            raise ValueError(f"没有编号为「{sid}」的情况；现有：{[x['id'] for x in d['items']]}")
        d["items"].remove(hit)
    return hit["内容"]


# ---------------------------------------------------------------- 发现与提议
def _clean(rows, longest: int) -> list[dict]:
    today, out = date.today(), []
    for x in rows if isinstance(rows, list) else []:
        content = redact(" ".join(str(x.get("内容") or "").split()))[:MAX_CHARS]
        end = _date(x.get("截止")) if x.get("截止") else today + timedelta(days=DEFAULT_DAYS)
        if content and end and end >= today:
            out.append({"内容": content, "截止": f"{min(end, today + timedelta(days=longest))}", "依据": redact(clip(str(x.get("依据") or ""), 200))})
    return out


def known(board: list[dict]) -> dict:
    """给提炼看的：已经记下的、你不要的、还等你处理的，都不用再提。"""
    d, by = load(), {c["id"]: c for c in board}
    cut = f"{date.today() - timedelta(days=KEEP_DAYS):%Y-%m-%d}"
    left = [(cid, x["内容"]) for cid, p in d["proposals"].items() if not p.get("adopted") and p["date"] >= cut for x in p["items"]]
    waiting = lambda cid: cid in by and not by[cid]["搁置/归档"]
    return {"已记下的": [{k: x[k] for k in ("内容", "截止")} for x in active(d=d)], "等用户确认的": [t for cid, t in left if waiting(cid)],
            "用户不要的": [t for cid, t in left if not waiting(cid)] + [t for p in d["proposals"].values() if p["date"] >= cut for t in p.get("refused") or []]}


def _list(items: list[dict]) -> str:
    return "\n".join(f"{i}. {x['内容']}（到 {x['截止']}）" for i, x in enumerate(items, 1))


def fresh(app: App, rows, board: list[dict]) -> list[dict]:
    """能提议的：格式对、没过期、没提过。"""
    if not app.cfg["situation"]:
        return []
    k = known(board)
    seen = {x["内容"] for x in k["已记下的"]} | set(k["等用户确认的"]) | set(k["用户不要的"])
    return [x for x in _clean(rows, MAX_FOUND_DAYS) if x["内容"] not in seen and x["依据"]][:MAX_NEW]


def propose(app: App, rows, now: datetime) -> dict | None:
    """返回简报里要提的那张卡 {标题, id, 说明}；没有就 None。"""
    board, today = app.board.read(), f"{date.today():%Y-%m-%d}"
    d = load()
    for c in board:                                   # 上一张没处理：都过期了就收起来，否则不再堆一张
        p = d["proposals"].get(c["id"])
        if not p or p.get("adopted") or c["搁置/归档"]:
            continue
        if c.get("状态") != LANE_SUGGEST or any(x["截止"] >= today for x in p["items"]):
            return None
        app.board.update(c["id"], {"搁置/归档": True, "下一步": "都已过期，自动搁置"})
    items = fresh(app, rows, board)
    if not items:
        return None
    name = f"近期情况 {now:%m-%d}：{len(items)} 条，要不要记下"
    with _edit(app) as d:
        cid = app.board.create([{
            "标题": name, "状态": LANE_SUGGEST, "类型": TYPES[0], "优先级": "P2", "生成日期": f"{now:%Y-%m-%d %H:%M}",
            "任务说明": "从最近的消息里看出这些情况。你同意后，提建议和做方案时会考虑，到期自动失效：\n" + _list(items),
            "下一步": "直接拖 = 都记下；写反馈再拖 = 按你的意思改；搁置 = 不要", "最新进展": HOW,
            "依据": "\n".join(f"第 {i} 条：{x['依据']}" for i, x in enumerate(items, 1))}])[0]
        cut = f"{date.today() - timedelta(days=KEEP_DAYS):%Y-%m-%d}"
        alive = {c["id"] for c in board}
        d["proposals"] = {k: p for k, p in d["proposals"].items() if p["date"] >= cut or k in alive}      # 卡还在看板上的要留着，否则会被当成普通任务
        d["proposals"][cid] = {"date": today, "items": items}
    log(f"近期情况：提议 {len(items)} 条")
    return {"标题": name, "id": cid, "说明": "；".join(x["内容"] for x in items)}


# ---------------------------------------------------------------- 采纳、修改、撤销
def on_arrive(app: App, card: dict) -> None:
    cid, fb = card["id"], (card.get("我的反馈") or "").strip()
    p, today = load()["proposals"][cid], f"{date.today():%Y-%m-%d}"
    kept, refused = p["items"], list(p.get("refused") or [])
    if fb:
        app.board.update(cid, {"状态": LANE_AGENT, "进度": P_REVISE, "下一步": "正在按你的反馈修改，无需操作"})
        res = json.loads(app.ask(fill("situation_edit", today=f"{date.today()}（周{'一二三四五六日'[date.today().weekday()]}）", feedback=fb, days=DEFAULT_DAYS,
                                      items=json.dumps([{k: x[k] for k in ("内容", "截止")} for x in kept], ensure_ascii=False, indent=1)),
                                 Caps(), app.home / "state" / "situation_edit", "json")["result"])
        if not isinstance(res.get("items"), list):
            raise RuntimeError("没能按反馈改好近期情况，原来的没有变")
        new = _clean(res["items"], MAX_DAYS)
        if len(new) < len(res["items"]):
            raise RuntimeError("改出来的内容或日期不对，原来的没有变")
        refused = [t for t in dict.fromkeys(refused + [x["内容"] for x in kept]) if t not in {x["内容"] for x in new}]
        kept = new
    kept = [x for x in kept if x["截止"] >= today]    # 放了几天才拖的，过期的不再记
    with _edit(app) as d:
        d["items"] = [x for x in d["items"] if x.get("卡片") != cid]
        _put(d, kept, YOU if fb else FOUND, cid)
        d["proposals"][cid].update(items=kept, adopted=True, refused=refused)
    head = f"💬 你的反馈：{fb[:500]}\n\n" if fb else ""
    app.board.update(cid, {"状态": LANE_DONE, "进度": None, "我的反馈": None, "下一步": "已记下，到期自动失效" if kept else "没有记下任何一条",
                           "最新进展": head + ("✅ 已记下，到期自动失效：\n" + _list(kept) if kept else "✅ 这张卡上的情况都没有记下（不要了，或已经过期）。") + f"\n\n{HOW_KEPT}"})
    app.notify(title="✅ 近期情况已记下" if kept else "✅ 没有记下近期情况", sub=card["标题"][:40], kind="done", card=cid,
               body=clip("；".join(f"{x['内容']}（到 {x['截止'][5:]}）" for x in kept), 200) or "这张卡上的情况都没有记下", how="变了：写「我的反馈」再拖，例如「第 1 条延到下周三」")
    log(f"{cid} 近期情况已更新：{len(kept)} 条")
