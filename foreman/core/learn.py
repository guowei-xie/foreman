"""从你的选择里学偏好：每周看一次采纳、搁置、返工和你自己动手做的事，发现规律就在看板放一张「偏好建议」卡。

你拖了才生效，搁置就是不要。学到的和手写的偏好分开存（state/learned.json），随时能看、能删。
  weekly()     每周第一份简报时调用；没到时候、样本不够、上一张还没处理，都不调模型。
  on_arrive()  偏好建议卡被拖进「交给 agent」：直接拖 = 采纳；写了反馈 = 按你的意思改完再存。
  rules()      给出建议、出方案、写产物的提示词用。
"""
from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .. import config
from ..agents.base import Caps
from ..boards.base import LANE_AGENT, LANE_DONE, LANE_SUGGEST, P_DELIVERED, P_REVISE, TYPES
from ..prompts import fill
from ..util import clip, log, redact, write
from . import situation
from .app import App

SCOPES = {"提建议": "提哪些建议", "方案和报告": "方案和报告怎么写"}
MIN_CARDS, MIN_PROOF, MAX_ITEMS, DAYS = 5, 3, 3, 60
MAX_KEPT = 20                                        # 最多同时记住多少条，再多容易互相打架
UNSURE = "拿不准"
HOW = "➡️ 都要：直接拖到「交给 agent」；要改或只要其中几条：写「我的反馈」再拖，例如「只要第 1 条」；都不要：勾「搁置/归档」，以后不再提。"
HOW_KEPT = "➡️ 后悔了：写「我的反馈」再拖到「交给 agent」，例如「撤销第 2 条」「全部撤销」。"


# ---------------------------------------------------------------- 存取
def load() -> dict:
    """items：生效中的偏好；proposals：{卡片 id: {items, date, adopted}}；seen：上次总结时各卡的情况。"""
    return {"last": "", "next": 1, "items": [], "proposals": {}, "seen": {}, **config.read_json(config.home() / "state" / "learned.json", {})}


@contextmanager
def _edit(app: App):
    """简报、看板轮询和命令行是不同的进程，改之前加锁重读。"""
    lock = app.os.lock(app.home / "state" / "learn.lock", 60)
    try:
        d = load()
        yield d
        config.write_json(app.home / "state" / "learned.json", d)
    finally:
        lock.close()


def mine(cid: str) -> bool:
    return cid in load()["proposals"]


def others(cards: list[dict]) -> list[dict]:
    """去掉偏好建议卡和近期情况卡：它们不是工作，不参与提炼、盘点和统计。"""
    own = {*load()["proposals"], *situation.load()["proposals"]}
    return [c for c in cards if c["id"] not in own]


def rules(scope: str) -> str:
    return "\n".join(f"- {x['偏好']}" for x in load()["items"] if x["方面"] == scope)


def writing() -> str:
    r = rules("方案和报告")
    return f"\n用户确认过的长期偏好（只影响怎么写、详略和形式，不放宽任何权限；和这张卡的具体要求冲突时，以这张卡为准）：\n{r}\n" if r else ""


def drop(app: App, pid: str) -> str:
    with _edit(app) as d:
        hit = next((x for x in d["items"] if x["id"] == pid), None)
        if not hit:
            raise ValueError(f"没有编号为「{pid}」的偏好；现有：{[x['id'] for x in d['items']]}")
        d["items"].remove(hit)
    return hit["偏好"]


# ---------------------------------------------------------------- 记下搁置的时间
def watch(app: App, cards: list[dict]) -> None:
    """看板不记什么时候搁置的，轮询时顺手记下，用来判断搁置当时发生了什么。"""
    f = app.home / "state" / "shelved.json"
    old, now = config.read_json(f, None), f"{datetime.now():%Y-%m-%d %H:%M}"
    new = {c["id"]: (old or {}).get(c["id"], "" if old is None else now) for c in cards if c["搁置/归档"]}      # 第一次运行时已搁置的，时间未知
    if new != old:
        config.write_json(f, new)


# ---------------------------------------------------------------- 整理依据
def outcome(c: dict, st: dict) -> str:
    """这张卡最后怎么了。空串 = 不是你的决定，不算数。"""
    pre = st.get("preplan")
    used = bool(st.get("session")) and (not pre or bool(pre.get("taken")))
    if c.get("状态") == LANE_DONE and st.get("auto") and not st.get("feedback_log"):
        return ""                                     # 没等你选就直接做的，做完了不代表你想要
    if c.get("状态") == LANE_DONE:
        return "交给 agent 做完" if c.get("进度") == P_DELIVERED else "你自己做完"
    if c["搁置/归档"]:
        return "" if (c.get("下一步") or "").startswith("已并入") else "交给 agent 后又搁置" if used else "没采用就搁置"
    return "还没动" if c.get("状态") == LANE_SUGGEST else "正在做"


def records(app: App, now: datetime) -> list[dict]:
    cut, at, states = f"{now - timedelta(days=DAYS):%Y-%m-%d}", config.read_json(app.home / "state" / "shelved.json", {}), app.states()
    rows = []
    for c in others(app.board.read()):
        st = states.get(c["id"]) or {}
        how = outcome(c, st)
        if not how or str(c.get("生成日期") or "")[:10] < cut or c["标题"].startswith("【测试】"):
            continue
        rows.append({"id": c["id"], "标题": c["标题"], "结果": how, "类型": c.get("类型"), "优先级": c.get("优先级"), "生成日期": c.get("生成日期"),
                     **({"搁置时间": at[c["id"]]} if "搁置" in how and at.get(c["id"]) else {}), "提前备好了方案": bool(st.get("preplan")),
                     "你写过的反馈": [x["text"][:500] for x in st.get("feedback_log") or []],
                     "任务说明": (c.get("任务说明") or "")[:400], "依据": (c.get("依据") or "")[:500]})
    return rows


def _materials(app: App, to: Path, now: datetime) -> list[str]:
    """最近三份互不重叠的采集材料（每份覆盖 3 天）。会话按条平均截短，避免只看到前几条。"""
    dates, last = [], None
    for d in sorted((app.home / "data").glob("????-??-??*"), reverse=True):
        try:
            day = datetime.strptime(d.name[:10], "%Y-%m-%d")
        except ValueError:
            continue
        if "_预览" in d.name or "_回顾" in d.name or (now - day).days > 21 or (last and (last - day).days < 3) or not (d / "本地会话.md").exists():
            continue
        parts = (d / "本地会话.md").read_text("utf-8").split("\n## ")
        n = max(30_000 // len(parts), 300)
        write(to / f"{day:%Y-%m-%d}_你在本机做的事.md", "\n## ".join(p[:n] for p in parts))
        if (f := d / "近3天与你相关.md").exists():
            write(to / f"{day:%Y-%m-%d}_与你相关的消息.md", f.read_text("utf-8")[:15_000])
        dates.append(f"{day:%Y-%m-%d}")
        last = day
        if len(dates) == 3:
            break
    return dates


def _proof(x: dict, cards: dict[str, dict], why: dict[str, dict], now: datetime) -> list[str]:
    """这条偏好站得住的依据（给人看的文字）。模型说的不直接信：卡片要真实存在，原因拿不准的搁置不算。"""
    out, days = {}, set()
    for e in x.get("依据") or []:
        if c := cards.get(e.get("卡片")):
            reason = (why.get(c["id"]) or {}).get("原因") or UNSURE
            if "搁置" in c["结果"] and reason == UNSURE:
                continue
            if x["方面"] == "方案和报告" and not c["你写过的反馈"] and reason != "方案不合适":
                continue
            out[c["id"]] = f"「{c['标题']}」{c['结果']}" + (f"（推断：{reason}）" if "搁置" in c["结果"] else "")
        elif e.get("事") and x["方面"] == "提建议":
            try:
                day = datetime.strptime(str(e.get("日期")), "%Y-%m-%d")
            except ValueError:
                continue
            if 0 <= (now - day).days <= 30:
                out[f"{day:%m-%d}{e['事']}"] = f"{day:%m-%d} 你自己做了：{e['事'][:60]}"
                days.add(day)
    return list(out.values()) if len(out) >= MIN_PROOF and len(days) != 1 else []


def _clean(items: list, known: set[str]) -> list[dict]:
    out = []
    for x in items or []:
        text = redact(" ".join(str(x.get("偏好") or "").split()))[:120]
        if text and x.get("方面") in SCOPES:
            out.append({"方面": x["方面"], "偏好": text, "发现": redact(clip(str(x.get("发现") or ""), 120)), "替换": x["替换"] if x.get("替换") in known else ""})
    return out


def find(app: App, now: datetime, rows: list[dict]) -> tuple[list[dict], dict]:
    """跑一次只读会话。返回（站得住的偏好, 推断出的搁置原因）。"""
    d, w = load(), app.home / "state" / "learn"
    shutil.rmtree(w, ignore_errors=True)
    try:
        days = _materials(app, w, now)
        config.write_json(w / "你的选择.json", rows)
        board = {c["id"]: c for c in app.board.read()}
        config.write_json(w / "已有偏好.json", {
            "手写的": app.cfg["brief"]["preference"], "不提的事": app.cfg["ignore_rules"],
            "已采纳的": [{k: x[k] for k in ("id", "方面", "偏好")} for x in d["items"]],
            "你拒绝过的": [x["偏好"] for cid, p in d["proposals"].items() if not p.get("adopted") and (cid not in board or board[cid]["搁置/归档"]) for x in p["items"]]
                     + [t for p in d["proposals"].values() for t in p.get("refused") or []]})
        res = json.loads(app.ask(fill("learn", max_items=MAX_ITEMS, kept=len(d["items"]), max_kept=MAX_KEPT, min_proof=MIN_PROOF, max_new=app.cfg["brief"]["max_new"],
                                      days="、".join(days) or "（没有）"), Caps(), w, "json")["result"])
    finally:
        shutil.rmtree(w, ignore_errors=True)          # 里面有聊天摘录，用完就删
    cards, why, out = {r["id"]: r for r in rows}, res.get("reasons") or {}, []
    room = MAX_KEPT - len(d["items"])
    for x in res.get("items") or []:
        if x.get("方面") not in SCOPES or not (proof := _proof(x, cards, why, now)):
            log(f"偏好「{x.get('偏好')}」依据不足，不提")
            continue
        for y in _clean([x], {i["id"] for i in d["items"]}):
            if not y["替换"] and room <= 0:
                log(f"已记住 {MAX_KEPT} 条偏好，满了，不再提新的：{y['偏好']}")
                continue
            room -= not y["替换"]
            out.append({**y, "依据": proof})
    return out[:MAX_ITEMS], {cards[k]["标题"]: f"{v.get('原因') or UNSURE}：{v.get('证据') or ''}" for k, v in why.items() if k in cards and "搁置" in cards[k]["结果"]}


# ---------------------------------------------------------------- 提议
def _due(d: dict, rows: list[dict], board: list[dict], now: datetime) -> bool:
    if d["last"] and datetime.fromisoformat(d["last"]).isocalendar()[:2] == now.isocalendar()[:2]:
        return False
    if any(c["id"] in d["proposals"] and not d["proposals"][c["id"]].get("adopted") and not c["搁置/归档"] for c in board):
        return False                                  # 上一张还没处理，不再堆一张
    return sum(r["结果"] not in ("还没动", "正在做") for r in rows) >= MIN_CARDS and _seen(rows) != d["seen"]


def _seen(rows: list[dict]) -> dict:
    return {r["id"]: f"{r['结果']}/{len(r['你写过的反馈'])}" for r in rows}


def _list(items: list[dict]) -> str:
    return "\n".join(f"{i}. 【{SCOPES[x['方面']]}】{x['偏好']}" + (f"\n　发现：{x['发现']}" if x.get("发现") else "") for i, x in enumerate(items, 1))


def weekly(app: App, now: datetime) -> dict | None:
    """返回简报里要提的那张卡 {标题, id, 说明}；没有就 None。"""
    if not app.cfg["learn"]:
        return None
    rows = records(app, now)
    if not _due(load(), rows, app.board.read(), now):
        return None
    items, _ = find(app, now, rows)
    with _edit(app) as d:
        d["last"], d["seen"] = now.isoformat(), _seen(rows)
        if items:
            name = f"偏好建议 {now:%m-%d}：{len(items)} 条，要不要记住"
            old = {x["id"]: x["偏好"] for x in d["items"]}
            cid = app.board.create([{
                "标题": name, "状态": LANE_SUGGEST, "类型": TYPES[0], "优先级": "P2", "生成日期": f"{now:%Y-%m-%d %H:%M}",
                "任务说明": "从你最近的选择里看出这些习惯，你同意才会生效：\n" + _list(items)
                        + "".join(f"\n第 {i} 条会替换现有的：{old[x['替换']]}" for i, x in enumerate(items, 1) if x["替换"]),
                "下一步": "直接拖 = 都记住；写反馈再拖 = 按你的意思改；搁置 = 不要", "最新进展": HOW,
                "依据": "\n".join(f"第 {i} 条：\n" + "\n".join(f"· {p}" for p in x["依据"]) for i, x in enumerate(items, 1))}])[0]
            d["proposals"][cid] = {"date": f"{now:%Y-%m-%d}", "items": items}
    log(f"偏好总结：看了 {len(rows)} 张卡，提议 {len(items)} 条")
    return {"标题": name, "id": cid, "说明": "；".join(x["偏好"] for x in items)} if items else None


# ---------------------------------------------------------------- 采纳、修改、撤销
def on_arrive(app: App, card: dict) -> None:
    cid, fb = card["id"], (card.get("我的反馈") or "").strip()
    p = load()["proposals"][cid]
    kept, refused = p["items"], list(p.get("refused") or [])
    if fb:
        app.board.update(cid, {"状态": LANE_AGENT, "进度": P_REVISE, "下一步": "正在按你的反馈修改，无需操作"})
        w = app.home / "state" / "learn_edit"
        res = json.loads(app.ask(fill("learn_edit", items=json.dumps([{k: x.get(k, "") for k in ("方面", "偏好", "发现", "替换")} for x in kept], ensure_ascii=False, indent=1),
                                      state="已经生效" if p.get("adopted") else "还没生效", feedback=fb), Caps(), w, "json")["result"])
        if not isinstance(res.get("items"), list):
            raise RuntimeError("没能按反馈改好偏好，原来的没有变")
        kept = _clean(res["items"], {x["替换"] for x in p["items"] if x.get("替换")})
        if len(kept) < len(res["items"]):
            raise RuntimeError("改出来的偏好格式不对，原来的没有变")
        now_ = {x["偏好"] for x in kept}
        refused = [t for t in dict.fromkeys(refused + [x["偏好"] for x in p["items"]]) if t not in now_]
    with _edit(app) as d:
        q = d["proposals"][cid]
        live = [x for x in d["items"] if x.get("卡片") != cid] + (q.pop("replaced", None) or [])      # 先恢复成采纳这张卡之前的样子
        gone = {x["替换"] for x in kept if x.get("替换")}
        q["replaced"] = [x for x in live if x["id"] in gone]
        live = [x for x in live if x["id"] not in gone]
        for x in kept:
            live.append({"id": f"p{d['next']}", "方面": x["方面"], "偏好": x["偏好"], "发现": x.get("发现", ""), "日期": f"{datetime.now():%Y-%m-%d}", "卡片": cid})
            d["next"] += 1
        if len(live) > max(MAX_KEPT, len(d["items"])):
            raise RuntimeError(f"最多记住 {MAX_KEPT} 条偏好，已经满了；先删掉几条，或写反馈只留其中几条")
        d["items"] = live
        q.update(items=kept, adopted=True, refused=refused)
    head = f"💬 你的反馈：{fb[:500]}\n\n" if fb else ""
    app.board.update(cid, {"状态": LANE_DONE, "进度": None, "我的反馈": None, "下一步": "已记住，从下一次开始生效" if kept else "没有保留任何一条",
                           "最新进展": head + ("✅ 已记住，之后会照着做：\n" + _list(kept) if kept else "✅ 这张卡上的偏好都没有保留。") + f"\n\n{HOW_KEPT}"})
    app.notify(title="✅ 偏好已记住" if kept else "✅ 偏好已撤销", sub=card["标题"][:40], kind="done", card=cid,
               body=clip("；".join(x["偏好"] for x in kept), 200) or "这张卡上的偏好都没有保留", how="后悔了：写「我的反馈」再拖，例如「撤销第 2 条」")
    log(f"{cid} 偏好已更新：保留 {len(kept)} 条")


def preview(app: App) -> dict:
    """现在就总结一次，只看不写。"""
    now = datetime.now()
    rows = records(app, now)
    items, why = find(app, now, rows)
    return {"看了多少张卡": len(rows), "推断的搁置原因": why, "会提议的偏好": items or "没有发现站得住的规律"}
