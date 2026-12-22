"""每日采集：各信息源取材料 → 脱敏落盘 → 一次只读会话提炼 → 写看板 + 推送简报。

时间窗按来源分别记：某个来源今天失败，下次从它上次成功的地方补。
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from .. import config, lark, sources
from ..agents.base import Caps
from ..boards.base import LANE_DONE, LANE_SUGGEST, PRIORITIES, TYPES
from ..prompts import fill
from ..sources.base import Ctx
from ..sources.feishu_chat import FeishuChat, sent_at
from ..util import clip, log, redact, write
from . import brief, ledger
from .app import App

KEEP_DAYS, REMIND_DAYS = 30, 30


def _state(app: App) -> Path:
    return app.home / "state" / "collect.json"


def _reminded(app: App) -> Path:
    return app.home / "state" / "self_reminded.json"


# ---------------------------------------------------------------- 取材料
def gather(app: App, now: datetime, day: Path, since: datetime | None = None, wait=None) -> dict:
    """返回 {got: {名称: 统计}, failed: {名称: 原因}, start, shared}。全部来源都失败才算整体失败。

    wait：给了就在临时性失败（限频、超时）时隔一会儿只重取失败的来源；缺权限这类等也没用的不重取。"""
    last = config.read_json(_state(app), {}).get("sources", {})
    default = now.replace(hour=0, minute=0, second=0)
    got, failed, shared, starts = {}, {}, {}, []
    todo, r = sources.enabled(app.cfg), app.cfg["collect_retry"]
    for i in range(r["times"]):
        again = _pass(app, todo, now, day, since, last, default, got, failed, shared, starts)
        if not again or not wait or i == r["times"] - 1:
            break
        log(f"{'、'.join(s.title for s in again)} 是临时性失败，{r['wait_seconds'] // 60} 分钟后重取")
        wait(r["wait_seconds"])
        todo = again
    if not got:
        raise RuntimeError("所有信息源都没取到：" + "；".join(f"{k}：{v}" for k, v in failed.items()) if failed else "没有启用任何信息源")
    return {"got": got, "failed": failed, "start": min(starts), "shared": shared}


def _pass(app, todo, now, day, since, last, default, got, failed, shared, starts) -> list:
    """取一遍 todo 里的来源，返回值得再试的（临时性失败的，以及因它们而失败的）。"""
    again = []
    for s in todo:
        start = since or (datetime.fromisoformat(last[s.name]) if s.name in last else default)
        ctx = Ctx(start, now, day, app.cfg, sources.options(app.cfg, s), app.agent, shared, time.monotonic() + s.timeout)
        try:
            got[s.name] = s.collect(ctx)
            starts.append(start)
            failed.pop(s.name, None)
        except Exception as e:
            failed[s.name] = str(e)
            if isinstance(e, lark.Transient) or any(a.name in s.needs for a in again):
                again.append(s)
            log(f"来源「{s.title}」没取到：{type(e).__name__} {e}")
    return again


def distill(app: App, day: Path, start: datetime, now: datetime, got: list[str], failed: list[str], cards: list[dict]) -> dict:
    config.write_json(day / "看板现有卡片.json", [
        {"id": c["id"], "标题": c["标题"], "任务说明": (c.get("任务说明") or "")[:300], "状态": c.get("状态"), "进度": c.get("进度"),
         "搁置": c["收起"] and c.get("状态") != LANE_DONE, "归档": c["收起"] and c.get("状态") == LANE_DONE,
         "依据": (c.get("依据") or "")[:300]} for c in cards])
    config.write_json(day / "已提醒过.json", [{"事项": v["事项"], "提醒日期": v["date"]} for v in config.read_json(_reminded(app), {}).values()])
    title = {s.name: s for s in sources.BUILTIN}
    cfg, p = app.cfg, app.cfg["profile"]
    prompt = fill("distill", start=f"{start:%m-%d %H:%M}", end=f"{now:%m-%d %H:%M}", max_new=cfg["brief"]["max_new"],
                  profile="；".join(x for x in (p["role"], p["duties"]) if x) or "（没有填写，从材料里判断）",
                  materials="\n".join(title[n].material for n in got),
                  missing=("今天没取到的来源：" + "、".join(title[n].title for n in failed) + "。涉及它们的判断要更保守。\n") if failed else "",
                  code_can="、在登记的代码仓库新分支里改代码并本地提交" if cfg["repos"] else "（没有登记代码仓库，不要提需要改代码的建议）",
                  types="|".join(TYPES) if cfg["repos"] else TYPES[0],
                  ignore="\n".join(f"- {r}" for r in cfg["ignore_rules"]) or "- （无）", preference=cfg["brief"]["preference"].strip() or "（无）")
    res = json.loads(app.ask(prompt, Caps(), day, "json")["result"])
    write(day / "提炼结果.json", json.dumps(res, ensure_ascii=False, indent=1))
    return res


# ---------------------------------------------------------------- 核实「要你亲自处理」
def verify(app: App, res: dict, now: datetime, shared: dict) -> tuple[list[dict], list[tuple[str, str]], dict]:
    """回原会话看你是否已处理、去掉提醒过的。返回（保留, [(事项, 去掉的原因)], 推送成功后要写入的提醒记录）。"""
    chat, old = FeishuChat(), config.read_json(_reminded(app), {})
    ctx = Ctx(now, now, app.home, app.cfg, {}, app.agent, shared, time.monotonic() + 600)
    kept, dropped, new = [], [], {}
    for s in res.get("self") or []:
        name, mid = s.get("事项") or "", (s.get("原消息id") or "").strip()
        seen = old.get(mid) or next((v for v in old.values() if v["事项"] == name), None)
        if s.get("来源") == "聊天" or mid:
            try:
                ask = chat.find(ctx, mid) if mid.startswith("om_") else None
                if not ask:
                    dropped.append((name, "找不到原消息"))
                    continue
                if (ask.get("sender") or {}).get("sender_type") == "app":
                    dropped.append((name, "原消息是机器人转述，不算依据"))
                    continue
                # 提醒过之后又有人追问（消息比上次提醒晚）→ 可以再提醒一次
                if mid in old or (seen and sent_at(ask) <= datetime.fromisoformat(seen.get("at") or seen["date"] + "T23:59:59")):
                    dropped.append((name, f"{(old.get(mid) or seen)['date']} 已提醒过"))
                    continue
                if why := chat.handled(ctx, ask):
                    dropped.append((name, why))
                    continue
                s["链接"] = ask.get("message_app_link") or s.get("链接", "")
            except Exception as e:                    # 核实失败不吞事项，照常提醒；但提醒过的不重复
                log(f"核实「{name}」失败：{e}")
                if seen:
                    dropped.append((name, f"{seen['date']} 已提醒过"))
                    continue
        elif seen:
            dropped.append((name, f"{seen['date']} 已提醒过"))
            continue
        kept.append(s)
        new[mid or name] = {"事项": name, "date": f"{now:%Y-%m-%d}", "at": now.isoformat()}
    return kept, dropped, new


# ---------------------------------------------------------------- 写看板
def apply(app: App, res: dict, cards: list[dict], now: datetime) -> dict:
    by, out = {c["id"]: c for c in cards}, {"new": [], "updates": [], "revive": [], "done": []}
    new = [x for x in res.get("new") or [] if x.get("标题")][:app.cfg["brief"]["max_new"]]
    if new:
        for x in new:
            x["优先级"] = x.get("优先级") if x.get("优先级") in PRIORITIES else "P2"
            x["类型"] = x.get("类型") if x.get("类型") in TYPES and app.cfg["repos"] else TYPES[0]
        ids = app.board.create([{
            "标题": redact(x["标题"])[:30], "任务说明": redact(x.get("任务说明") or ""), "下一步": redact(x.get("下一步") or x.get("定级理由") or "")[:60],
            "状态": LANE_SUGGEST, "类型": x["类型"], "优先级": x["优先级"], "生成日期": f"{now:%Y-%m-%d %H:%M}",
            "依据": redact(f"{x.get('依据') or ''}\n定级：{x['优先级']}，{x.get('定级理由') or ''}")} for x in new])
        out["new"] = [{"标题": x["标题"], "id": i, "优先级": x["优先级"], "说明": x.get("下一步"), "详述": x.get("定级理由")} for x, i in zip(new, ids)]
    for u in res.get("updates") or []:
        c = by.get(u.get("id"))
        if c and not c["收起"] and u.get("进展"):
            app.board.update(c["id"], {"依据": redact(f"{now:%m-%d} 新进展：{u['进展']}\n\n{c.get('依据') or ''}")})
            out["updates"].append({"标题": c["标题"], "id": c["id"], "说明": u.get("简述") or u["进展"], "详述": u["进展"]})
    for r in res.get("revive") or []:
        c = by.get(r.get("id"))
        if c and c["收起"] and c.get("状态") != LANE_DONE and r.get("原因"):      # 只认搁置的卡片
            app.board.update(c["id"], {"收起": False, "状态": LANE_SUGGEST, "进度": None, "下一步": redact(f"搁置的事有新变化：{r['原因']}")[:60],
                                       "依据": redact(f"{now:%m-%d} 自动取消搁置：{r['原因']}\n\n{c.get('依据') or ''}")})
            out["revive"].append({"标题": c["标题"], "id": c["id"], "说明": r.get("简述") or r["原因"], "详述": r["原因"]})
    for r in res.get("done") or []:
        c = by.get(r.get("id"))
        if c and not c["收起"] and c.get("状态") == LANE_SUGGEST and r.get("证据"):   # 只动还在「建议」泳道的卡
            app.board.update(c["id"], {"状态": LANE_DONE, "进度": None, "下一步": f"你已自己做完，{app.cfg['archive_days']} 天后自动归档",
                                       "最新进展": redact(f"✅ 你已自行完成（{now:%m-%d} 采集时发现）：{r['证据']}\n\n判断错了的话，把卡片拖回「建议」即可。")})
            out["done"].append({"标题": c["标题"], "id": c["id"], "说明": r.get("简述") or r["证据"], "详述": r["证据"]})
    return out


def _preview(app: App, res: dict, cards: list[dict]) -> dict:
    """不写看板时的简报内容。"""
    by = {c["id"]: c["标题"] for c in cards}
    pick = lambda k, d: [{"标题": by[x["id"]], "id": x["id"], "说明": x.get("简述") or x.get(d), "详述": x.get(d)} for x in res.get(k) or [] if x.get("id") in by]
    return {"new": [{"标题": x["标题"], "优先级": x.get("优先级", "P2"), "说明": x.get("下一步"), "详述": x.get("定级理由")}
                    for x in (res.get("new") or [])[:app.cfg["brief"]["max_new"]]],
            "updates": pick("updates", "进展"), "revive": pick("revive", "原因"), "done": pick("done", "证据")}


# ---------------------------------------------------------------- 主流程
def once(app: App, *, dry: bool = False, since: datetime | None = None, material: Path | None = None,
         wait=None) -> brief.Note:
    """dry：只生成预览，不写看板、不推送、不推进时间窗。material：用已有的材料目录重新提炼。"""
    now = datetime.now().replace(microsecond=0)
    if material:
        meta = config.read_json(material / "来源.json", {})
        g = {"got": meta.get("got") or {}, "failed": meta.get("failed") or {}, "start": datetime.fromisoformat(meta["start"]) if meta.get("start") else now, "shared": {}}
        day = material
    else:
        base = app.home / "data"
        day = base / (f"{now:%Y-%m-%d}" + ("_预览" if dry else ""))
        if day.exists() and any(day.iterdir()):       # 同一天重跑：旧的保留，新的另起目录
            day = day.with_name(f"{day.name}_{now:%H%M%S}")
        day.mkdir(parents=True, exist_ok=True)
        g = gather(app, now, day, since, wait)
        config.write_json(day / "来源.json", {"got": g["got"], "failed": g["failed"], "start": g["start"].isoformat(), "end": now.isoformat()})
    names = {s.name: s.title for s in sources.BUILTIN}
    log(f"采集完成（{'预览，' if dry else ''}{day.name}）：" + "，".join(f"{names[k]} {v}" for k, v in g["got"].items()))
    cards = app.board.read()
    res = distill(app, day, g["start"], now, list(g["got"]), list(g["failed"]), cards)
    kept, dropped, reminded = verify(app, res, now, g["shared"])

    warnings: list[str] = []
    data = _preview(app, res, cards) if dry else apply(app, res, app.board.read(), now)
    if not dry:                                       # 看板已写入：先记下时间窗，后面再失败重试也不会重复建卡
        st = config.read_json(_state(app), {})
        config.write_json(_state(app), {"sources": {**st.get("sources", {}), **{k: now.isoformat() for k in g["got"]}}, "last_dir": str(day), "last_ok": now.isoformat()})
        try:
            rv = ledger.review(app)
            gone = set(rv["gone"])
            data["new"] = [x for x in data["new"] if x["id"] not in gone]
            data["merged"] = [{"标题": t, "id": k, "说明": "并入了 " + "、".join(f"「{x}」" for x in xs)} for k, t, xs, _ in rv["merged"]]
            data["hints"] = [{"标题": t, "id": i, "说明": why} for i, t, why in rv["hints"]]
            data["overview"] = rv["overview"]
        except Exception as e:
            log(f"调度盘点失败：{e}")
            warnings.append("调度盘点失败：" + clip(str(e), 80))
    data.update(date=f"{now:%m-%d}", missing=[names[k] for k in g["failed"]], warnings=warnings,
                self=[{"标题": s["事项"], "链接": s.get("链接"), "说明": s.get("简述")} for s in kept])
    note = brief.build(app, data)
    write(day / "简报.md", brief.as_text(note) + "\n\n---\n\n" + (res.get("brief") or "")
          + ("\n\n### 核实后去掉的「要你亲自处理」（上文如仍提到，以这里为准）\n" + "\n".join(f"- {n}：{w}" for n, w in dropped) if dropped else ""))
    if dry:
        return note
    config.write_json(app.home / "state" / "last_brief.json", data)
    if app.notifier.send(note):                       # 真的发出去了才算提醒过
        cut = f"{now - timedelta(days=REMIND_DAYS):%Y-%m-%d}"
        old = {k: v for k, v in config.read_json(_reminded(app), {}).items() if v["date"] >= cut}
        if "self" in app.cfg["brief"]["sections"]:
            config.write_json(_reminded(app), {**old, **reminded})
    cleanup(app, now)
    log(f"采集收尾：新建议 {len(data['new'])}，进展 {len(data['updates'])}，本人事项 {len(kept)}（核实去掉 {len(dropped)}）")
    return note


def cleanup(app: App, now: datetime) -> None:
    for d in (app.home / "data").glob("????-??-??*"):
        try:
            if (now - datetime.strptime(d.name[:10], "%Y-%m-%d")).days > KEEP_DAYS:
                shutil.rmtree(d)
        except ValueError:
            pass


def run(app: App, since: datetime | None = None, sleep=time.sleep) -> bool:
    """定时入口：失败隔一会儿重试，最后仍失败才通知。"""
    lock = app.os.try_lock(app.home / "state" / "collect.lock")
    if not lock:
        log("已有一次采集在跑，这次跳过")
        return False
    try:
        r = app.cfg["collect_retry"]
        for i in range(1, r["times"] + 1):
            try:
                once(app, since=since, wait=sleep)
                return True
            except Exception as e:
                log(f"第 {i} 次采集失败：{type(e).__name__} {e}")
                if i == r["times"]:
                    app.notify(title="⚠️ 每日简报采集失败", body=clip(str(e), 150), kind="err", how=f"已重试 {i} 次；排查用 /foreman:doctor，修好后用 /foreman:brief 补跑")
                    return False
                sleep(r["wait_seconds"])
        return False
    finally:
        lock.close()
