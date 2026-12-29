"""全局台账与调度盘点：找重复、理依赖、共享背景。状态全部在 state/global.json，不靠常驻会话记忆。

  review()   全量盘点，跑一次只读会话。「建议」泳道自动合并重复、写顺序；所有未搁置/归档的卡写「关联」。
  note()     卡片交付时记下结论和可复用事实（不调模型）。
  context()  出 plan 时取上游 / 相关 / 同项目卡片的结论和事实。
"""
from __future__ import annotations

import html
import json
from datetime import datetime

from .. import config
from ..agents.base import Caps
from ..boards.base import LANE_DONE, LANE_SUGGEST
from ..prompts import fill
from ..util import first_line, log
from . import learn
from .app import App

MAX_FACTS, CONTEXT_CHARS = 12, 3000


def load() -> dict:
    d = config.read_json(config.home() / "state" / "global.json", {})
    d.setdefault("cards", {})
    for e in d["cards"].values():                     # 0.6 及更早叫「收起」
        if "收起" in e:
            e.setdefault("搁置/归档", e.pop("收起"))
    return d


def save(d: dict) -> None:
    config.write_json(config.home() / "state" / "global.json", d)


def _entry(d: dict, cid: str) -> dict:
    return d["cards"].setdefault(cid, {"事实": [], "依赖": [], "下游": [], "重复": []})


def _sync(d: dict, cards: list[dict]) -> None:
    for c in cards:
        _entry(d, c["id"]).update({"标题": c.get("标题") or "", "泳道": c.get("状态"), "搁置/归档": c.get("搁置/归档") is True})


def note(app: App, card: dict, summary: str, facts: list[str]) -> None:
    lock = app.os.lock(app.home / "state" / "ledger.lock", 60)      # 直接执行时会有几张卡同时交付
    try:
        _note(app, card, summary, facts)
    finally:
        lock.close()


def _note(app: App, card: dict, summary: str, facts: list[str]) -> None:
    d = load()
    _sync(d, [card])
    e = _entry(d, card["id"])
    today = f"{datetime.now():%Y-%m-%d}"
    e["结论"] = first_line(summary)[:200]
    old = [f for f in e["事实"] if f["内容"] not in facts]
    e["事实"] = ([{"内容": f[:300], "出处": "交付", "日期": today} for f in facts] + old)[:MAX_FACTS]
    e["更新"] = today
    save(d)
    render(app, d)


def context(cid: str) -> str:
    d = load()
    me = d["cards"].get(cid) or {}
    order = me.get("依赖", []) + me.get("重复", []) + me.get("下游", [])
    if proj := me.get("项目"):
        order += [k for k, e in d["cards"].items() if e.get("项目") == proj and k not in order]
    parts, used = [], 0
    for k in dict.fromkeys(order):
        e = d["cards"].get(k)
        if not e or k == cid or not (e.get("结论") or e.get("事实")):
            continue
        rel = ("上游（本卡依赖它）" if k in me.get("依赖", []) else "疑似重复" if k in me.get("重复", [])
               else "下游（会用本卡产物）" if k in me.get("下游", []) else "同项目")
        block = "\n".join([f"■「{e.get('标题', k)}」｜{rel}｜{e.get('泳道', '')}", *([f"  结论：{e['结论']}"] if e.get("结论") else []),
                           *(f"  - {f['内容']}（{f.get('日期', '')}）" for f in e.get("事实", []))])
        if used + len(block) > CONTEXT_CHARS:
            break
        parts.append(block)
        used += len(block)
    return ("\n【相关卡片的已知背景】以下来自看板上其他卡片的交付结论和已查清的事实，可以直接引用，不必重查；"
            "和本任务口径不一致或可能已过时的，以你核实的为准，并在 plan 里注明。\n" + "\n".join(parts) + "\n") if parts else ""


def touched(st: dict | None) -> bool:
    """有会话、不能自动合并。只是预出了 plan、你还没动过的不算。"""
    pre = (st or {}).get("preplan")
    return bool((st or {}).get("session")) and (not pre or bool(pre.get("taken")))


def _ask(app: App, cards: list[dict], states: dict, d: dict) -> dict:
    w = app.home / "state" / "review"
    config.write_json(w / "看板卡片.json", [
        {"id": c["id"], "标题": c["标题"], "泳道": c.get("状态"), "进度": c.get("进度"), "搁置/归档": c["搁置/归档"], "优先级": c.get("优先级"),
         "生成日期": c.get("生成日期"), "已被agent碰过": touched(states.get(c["id"])),
         "任务说明": (c.get("任务说明") or "")[:400], "依据": (c.get("依据") or "")[:600], "最新进展": (c.get("最新进展") or "")[:800]} for c in cards])
    config.write_json(w / "全局台账.json", d["cards"])
    return json.loads(app.ask(fill("review"), Caps(), w, "json")["result"])


def rel_text(e: dict, d: dict) -> str:
    """卡片上的「关联」：已搁置/归档的不列，已完成的上游算依赖已满足。"""
    get = lambda k: d["cards"].get(k) or {}
    live = lambda ks: [k for k in ks or [] if not get(k).get("搁置/归档")]
    t = lambda ks: "、".join(f"「{get(k).get('标题', k)}」" for k in ks)
    rows = [("⏳ 依赖：", [k for k in live(e.get("依赖")) if get(k).get("泳道") != LANE_DONE]),
            ("➡️ 供输入给：", live(e.get("下游"))), ("⚠️ 疑似重复：", live(e.get("重复")))]
    return "\n".join(h + t(ks) for h, ks in rows if ks)


def _judge(d: dict, res: dict, ids: set[str], today: str) -> None:
    """并进最新台账：只写项目 / 目标 / 依赖 / 重复；结论不动，事实只补空的。"""
    clean = lambda xs, me: [x for x in dict.fromkeys(xs or []) if x in ids and x != me]
    for cid, v in (res.get("cards") or {}).items():
        if cid in ids:
            e = _entry(d, cid)
            e.update(项目=(v.get("项目") or e.get("项目") or "").strip()[:20], 目标=(v.get("目标") or e.get("目标") or "")[:120],
                     依赖=clean(v.get("依赖"), cid), 重复=clean(v.get("重复"), cid))
    for e in d["cards"].values():
        e["下游"] = []
    for cid, e in d["cards"].items():
        for up in e.get("依赖", []):
            if up in d["cards"]:
                d["cards"][up]["下游"].append(cid)
    for cid, fs in (res.get("facts") or {}).items():
        e = d["cards"].get(cid)
        if e and not e.get("事实") and fs:
            e["事实"] = [{"内容": f[:300], "出处": "盘点补录", "日期": today} for f in fs][:MAX_FACTS]


def _num(v) -> int | None:
    return int(float(v)) if v not in (None, "") else None


def review(app: App) -> dict:
    """返回给简报用的结果：merged / gone / order / hints / overview。"""
    cards, before = learn.others(app.board.read()), load()
    _sync(before, cards)
    res = _ask(app, cards, app.states(), before)      # 要几分钟，在锁外做；这份台账只给模型看，不写回
    today = f"{datetime.now():%Y-%m-%d}"
    lock = app.poll_lock(wait=2400)                   # 和轮询器串行：看板始终只有一个后台写入者
    try:
        # 拿到锁后全部重读：期间可能拖过卡片，轮询器也可能交付了卡片、往台账里写了结论
        fresh = {c["id"]: c for c in learn.others(app.board.read())}
        states, d = app.states(), load()
        _sync(d, list(fresh.values()))
        _judge(d, res, set(fresh), today)
        in_lane = lambda i: i in fresh and fresh[i].get("状态") == LANE_SUGGEST and not fresh[i]["搁置/归档"]
        ok = lambda i: in_lane(i) and not touched(states.get(i))

        merged, gone = [], set()
        for m in res.get("merge") or []:
            keep = m.get("保留")
            extra = [x for x in dict.fromkeys(m.get("并入") or []) if x != keep and ok(x) and x not in gone]
            if not ok(keep) or keep in gone or not extra:
                continue
            kc = fresh[keep]
            add = "\n\n".join(f"—— 合并自「{fresh[x]['标题']}」（{today} 调度盘点）——\n{fresh[x].get('任务说明') or ''}\n{fresh[x].get('依据') or ''}" for x in extra)
            app.board.update(keep, {"依据": ((kc.get("依据") or "") + "\n\n" + add)[:20000]})
            for x in extra:
                app.board.update(x, {"搁置/归档": True, "顺序": None, "下一步": f"已并入「{kc['标题'][:30]}」",
                                     "最新进展": f"🔗 {today} 调度盘点判断和「{kc['标题']}」是同一件事，已并入那张卡（依据已合并过去）。"
                                               f"理由：{m.get('理由', '')}\n判断错了的话，取消勾选「搁置/归档」即可恢复。"})
                gone.add(x)
                d["cards"][x]["搁置/归档"] = True
            merged.append((keep, kc["标题"], [fresh[x]["标题"] for x in extra], m.get("理由", "")))

        order = [r for r in dict.fromkeys(res.get("order") or []) if in_lane(r) and r not in gone]
        order += sorted((r for r in fresh if in_lane(r) and r not in gone and r not in order), key=lambda r: str(fresh[r].get("生成日期") or ""))
        for i, cid in enumerate(order, 1):
            if _num(fresh[cid].get("顺序")) != i:
                app.board.update(cid, {"顺序": i})
        for cid, c in fresh.items():
            if cid not in order and cid not in gone and _num(c.get("顺序")) is not None:
                app.board.update(cid, {"顺序": None})

        hints, prev = [], {tuple(h) for h in (d.get("盘点") or {}).get("提醒", [])}
        for cid, c in fresh.items():
            if c["搁置/归档"] or cid in gone:
                continue
            e = d["cards"].get(cid, {})
            if (txt := rel_text(e, d)) != (c.get("关联") or "").strip():
                app.board.update(cid, {"关联": txt or None})
            dup = sorted(k for k in e.get("重复") or [] if not (d["cards"].get(k) or {}).get("搁置/归档"))
            if dup and c.get("状态") != LANE_SUGGEST:      # 其他泳道只提醒，且同一组只提醒一次
                hints.append((cid, c["标题"], "疑似重复：" + "、".join(f"「{(d['cards'].get(k) or {}).get('标题', k)}」" for k in dup), dup))
        d["盘点"] = {"时间": f"{datetime.now():%Y-%m-%d %H:%M}", "概览": res.get("overview", ""),
                   "合并": [{"保留": k, "并入": xs, "理由": why} for k, _, xs, why in merged],
                   "提醒": [[cid, *dup] for cid, _, _, dup in hints]}
        save(d)
        render(app, d)
    finally:
        lock.close()
    log(f"调度盘点：合并 {len(gone)} 张，排序 {len(order)} 张")
    return {"merged": merged, "gone": sorted(gone), "order": order, "overview": res.get("overview", ""),
            "hints": [(c, t, why) for c, t, why, dup in hints if (c, *dup) not in prev]}


def render(app: App, d: dict) -> None:
    """给人看的台账页（全局台账.html）。"""
    esc, groups = html.escape, {}
    for k, e in sorted(d["cards"].items(), key=lambda kv: (kv[1].get("搁置/归档", False), kv[1].get("泳道") or "")):
        groups.setdefault(e.get("项目") or "未归类", []).append((k, e))
    sec = []
    for proj, items in sorted(groups.items(), key=lambda kv: -sum(not e.get("搁置/归档") for _, e in kv[1])):
        sec.append(f"<h2>{esc(proj)}</h2>")
        for k, e in items:
            rel = esc(rel_text(e, d)).replace("\n", "<br>")
            facts = "".join(f"<li>{esc(f['内容'])} <span class=m>{esc(f.get('日期', ''))}</span></li>" for f in e.get("事实", []))
            sec.append(f"<div class='c{' off' if e.get('搁置/归档') else ''}'><a href='{esc(app.board.url(k))}'>{esc(e.get('标题', k))}</a> "
                       f"<span class=tag>{esc(e.get('泳道') or '')}{('·已归档' if e.get('泳道') == LANE_DONE else '·已搁置') if e.get('搁置/归档') else ''}</span>"
                       + (f"<div>{esc(e['目标'])}</div>" if e.get("目标") else "") + (f"<div class=r>{rel}</div>" if rel else "")
                       + (f"<div><b>结论</b>：{esc(e['结论'])}</div>" if e.get("结论") else "") + (f"<ul>{facts}</ul>" if facts else "") + "</div>")
    p = d.get("盘点") or {}
    ov = f"<p class=ov>{esc(p['概览'])}</p>" if p.get("概览") else ""
    (app.home / "全局台账.html").write_text(f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>主动助理 · 全局台账</title><style>
body{{margin:0;font:16px/1.7 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2328}}main{{max-width:780px;margin:0 auto;padding:16px}}
h1{{font-size:21px}}h2{{font-size:17px;border-bottom:1px solid #d8dee4;padding-bottom:4px;margin-top:28px}}
.c{{border:1px solid #d8dee4;border-radius:8px;padding:10px 12px;margin:10px 0}}.c.off{{opacity:.55}}
.tag{{font-size:13px;background:#eef1f4;border-radius:4px;padding:1px 6px}}.r{{background:#fff8c5;border-radius:6px;padding:4px 8px;margin:6px 0;font-size:15px}}
.m{{color:#59636e;font-size:13px}}ul{{padding-left:20px;margin:6px 0}}a{{color:#0969da;font-weight:600}}.ov{{background:#ddf4ff;border-radius:8px;padding:10px 12px}}
</style></head><body><main><h1>主动助理 · 全局台账</h1><div class=m>上次盘点 {esc(p.get('时间', '—'))} · 每次盘点和交付后自动刷新</div>
{ov}{''.join(sec)}</main></body></html>""", "utf-8")
