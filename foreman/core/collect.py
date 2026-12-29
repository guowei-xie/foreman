"""每日采集：各信息源取材料 → 脱敏落盘 → 一次只读会话提炼 → 写看板 + 推送简报。

时间窗按来源分别记：某个来源今天失败，下次从它上次成功的地方补。
"""
from __future__ import annotations

import copy
import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from .. import config, lark, rhythm, sources, upgrade
from ..agents.base import Caps
from ..boards.base import LANE_DONE, LANE_SUGGEST, PRIORITIES, TYPES
from ..prompts import fill
from ..sources.base import Ctx
from ..sources.feishu_chat import FeishuChat, sent_at
from ..sources.feishu_mail import FeishuMail
from ..util import clip, log, redact, write
from . import autorun, brief, clock, flow, learn, ledger, recap, situation, waiting
from .app import App

KEEP_DAYS, REMIND_DAYS, OPEN_DAYS = 30, 30, 3
PREPLAN_SECONDS = 1800                                # 预出 plan 到这个时长就不再开新的，免得简报太晚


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
         "搁置": c["搁置/归档"] and c.get("状态") != LANE_DONE, "归档": c["搁置/归档"] and c.get("状态") == LANE_DONE,
         "依据": (c.get("依据") or "")[:300]} for c in cards])
    config.write_json(day / "已提醒过.json", [{"事项": v["事项"], "提醒日期": v["date"]} for v in config.read_json(_reminded(app), {}).values()])
    config.write_json(day / "近期情况.json", situation.known(app.board.read()))
    config.write_json(day / "正在等别人.json", waiting.listing(app) if waiting.on(app) else [])
    title = {s.name: s for s in sources.BUILTIN}
    cfg, p = app.cfg, app.cfg["profile"]
    prompt = fill("distill", today=f"{now:%Y-%m-%d}（周{'一二三四五六日'[now.weekday()]}）", start=f"{start:%m-%d %H:%M}", end=f"{now:%m-%d %H:%M}", max_new=cfg["brief"]["max_new"],
                  profile="；".join(x for x in (p["role"], p["duties"]) if x) or "（没有填写，从材料里判断）",
                  materials="\n".join(title[n].about(sources.options(cfg, title[n])) for n in got),
                  missing=("今天没取到的来源：" + "、".join(title[n].title for n in failed) + "。涉及它们的判断要更保守。\n") if failed else "",
                  code_can="、在登记的代码仓库新分支里改代码并本地提交" if cfg["repos"] else "（没有登记代码仓库，不要提需要改代码的建议）",
                  types="|".join(TYPES) if cfg["repos"] else TYPES[0],
                  ignore="\n".join(f"- {r}" for r in cfg["ignore_rules"]) or "- （无）", preference=cfg["brief"]["preference"].strip() or "（无）",
                  learned=learn.rules("提建议") or "（无）", situation=situation.text() or "（无）",
                  max_situation=situation.MAX_NEW if cfg["situation"] else 0, max_waiting=5 if waiting.on(app) else 0)
    res = json.loads(app.ask(prompt, Caps(), day, "json")["result"])
    write(day / "提炼结果.json", json.dumps(res, ensure_ascii=False, indent=1))
    return res


# ---------------------------------------------------------------- 核实「要你亲自处理」
def verify(app: App, res: dict, now: datetime, shared: dict) -> tuple[list[dict], list[tuple[str, str]], dict]:
    """回原会话（邮件回原话题）看你是否已处理、去掉提醒过的。返回（保留, [(事项, 去掉的原因)], 推送成功后要写入的提醒记录）。"""
    chat, mail, old = FeishuChat(), FeishuMail(), config.read_json(_reminded(app), {})
    ctx = Ctx(now, now, app.home, app.cfg, {}, app.agent, shared, time.monotonic() + 600)
    kept, dropped, new = [], [], {}
    for s in res.get("self") or []:
        name, mid = s.get("事项") or "", (s.get("原消息id") or "").strip()
        seen = old.get(mid) or next((v for v in old.values() if v["事项"] == name), None)
        by_mail = s.get("来源") == "邮件"
        if by_mail:                                   # 邮件里的链接不可信，不放进简报
            s["链接"] = ""
        if s.get("来源") in ("聊天", "邮件") or mid:
            src = mail if by_mail else chat
            try:
                ask = src.find(ctx, mid) if mid and (by_mail or mid.startswith("om_")) else None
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
                if why := src.handled(ctx, ask):
                    dropped.append((name, why))
                    continue
                s["链接"] = ask.get("message_app_link") or s.get("链接", "")
                s["出处"] = ask.get("出处") or ""
            except Exception as e:                    # 核实失败不吞事项，照常提醒；但提醒过的不重复
                log(f"核实「{name}」失败：{e}")
                if seen:
                    dropped.append((name, f"{seen['date']} 已提醒过"))
                    continue
        elif seen:
            dropped.append((name, f"{seen['date']} 已提醒过"))
            continue
        kept.append(s)
        new[mid or name] = {"事项": name, "date": f"{now:%Y-%m-%d}", "at": now.isoformat(), "链接": s.get("链接") or "", **({"来源": "邮件"} if by_mail else {})}
    return kept, dropped, new


def still_open(app: App, now: datetime, shared: dict, skip: set[str]) -> list[dict]:
    """近几天提醒过、现在仍没看到你处理的。只列能回原会话核实的，核实不了就不提，避免误报。"""
    chat, mail, out, cut = FeishuChat(), FeishuMail(), [], f"{now - timedelta(days=OPEN_DAYS):%Y-%m-%d}"
    ctx = Ctx(now, now, app.home, app.cfg, {}, app.agent, shared, time.monotonic() + 600)
    for mid, v in config.read_json(_reminded(app), {}).items():
        by_mail = v.get("来源") == "邮件" and mid != v["事项"]
        if not (by_mail or mid.startswith("om_")) or mid in skip or v["date"] < cut:
            continue
        try:
            src = mail if by_mail else chat
            ask = src.find(ctx, mid)
            if ask and not src.handled(ctx, ask):
                out.append({"事项": v["事项"], "出处": ask.get("出处") or "", "链接": ask.get("message_app_link") or v.get("链接"), "简述": f"{v['date'][5:]} 提醒过，还没看到你处理"})
        except Exception as e:
            log(f"复查「{v['事项']}」失败，这次不提：{e}")
    return out


# ---------------------------------------------------------------- 几份简报之间的衔接
def _carry(app: App) -> Path:
    return app.home / "state" / "carry.json"


def hand_over(app: App, data: dict, held_self: list[dict]) -> None:
    """这一份没设的板块如果别的简报有，内容留给那一份；上一份留下来的，在这里并进来。"""
    mine = set(app.cfg["brief"]["sections"])
    others = {s for b in app.cfg["rhythm"]["briefs"] if b.get("kind") != "recap" for s in rhythm.content(app.base_brief, b)["sections"]} - mine - {"overview", "waiting"}      # 在等别人的有自己的状态，不用转交
    old = config.read_json(_carry(app), {})
    open_ = {c["id"] for c in app.board.read() if not c["搁置/归档"] and c.get("状态") == LANE_SUGGEST} if any(k in old and k in mine for k in ("new", "revive")) else set()
    for k in mine & set(old) - {"self"}:
        have = {x.get("id") for x in data.get(k) or []}
        data[k] = [x for x in old[k] if x.get("id") not in have and (k not in ("new", "revive") or x["id"] in open_)] + (data.get(k) or [])
    left = {k: (old.get(k) or []) + (held_self if k == "self" else data.get(k) or []) for k in others}
    config.write_json(_carry(app), {k: v[-50:] for k, v in left.items() if v})


# ---------------------------------------------------------------- 写看板
def from_mail(x: dict, got) -> bool:
    """这条是不是用到了邮件。外部的人也能发邮件，用到的不直接执行；模型没明说没用到的，都当作用到了。"""
    return "feishu_mail" in got and (x.get("含邮件") is not False or "邮件" in json.dumps({**x, "含邮件": 0}, ensure_ascii=False).replace("含邮件", ""))


def mark_mail(data: dict, res: dict, got) -> None:
    """给用到邮件的新建议做记号：本身用到的、这次被邮件补充了进展的、合并进了这类建议的。"""
    ids = {u.get("id") for u in res.get("updates") or [] if from_mail(u, got)}
    names = {x["标题"] for x in data["new"] if x.get("mail")}
    for x in data["new"]:
        if x["id"] in ids or any(m["id"] == x["id"] and names & set(m.get("并入") or []) for m in data.get("merged") or []):
            x["mail"] = True


def apply(app: App, res: dict, cards: list[dict], now: datetime, got=()) -> dict:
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
        out["new"] = [{"标题": x["标题"], "id": i, "优先级": x["优先级"], "说明": x.get("下一步"), "详述": x.get("定级理由"), **({"mail": True} if from_mail(x, got) else {})} for x, i in zip(new, ids)]
    for u in res.get("updates") or []:
        c = by.get(u.get("id"))
        if c and not c["搁置/归档"] and u.get("进展"):
            app.board.update(c["id"], {"依据": redact(f"{now:%m-%d} 新进展：{u['进展']}\n\n{c.get('依据') or ''}")})
            out["updates"].append({"标题": c["标题"], "id": c["id"], "说明": u.get("简述") or u["进展"], "详述": u["进展"]})
    for r in res.get("revive") or []:
        c = by.get(r.get("id"))
        if c and c["搁置/归档"] and c.get("状态") != LANE_DONE and r.get("原因"):      # 只认搁置的卡片
            app.board.update(c["id"], {"搁置/归档": False, "状态": LANE_SUGGEST, "进度": None, "下一步": redact(f"搁置的事有新变化：{r['原因']}")[:60],
                                       "依据": redact(f"{now:%m-%d} 自动取消搁置：{r['原因']}\n\n{c.get('依据') or ''}")})
            out["revive"].append({"标题": c["标题"], "id": c["id"], "说明": r.get("简述") or r["原因"], "详述": r["原因"]})
    for r in res.get("done") or []:
        c = by.get(r.get("id"))
        if c and not c["搁置/归档"] and c.get("状态") == LANE_SUGGEST and r.get("证据"):   # 只动还在「建议」泳道的卡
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


def _skipped(res: dict) -> str:
    """只进本机存档，用来查有没有漏掉要紧的。"""
    rows = [x for x in res.get("skipped") or [] if x.get("事项")]
    return "\n\n### 看到了但没提\n" + "\n".join(f"- {x['事项']}：{x.get('理由') or ''}" for x in rows) if rows else ""


def _found(app: App, res: dict) -> str:
    """预览不放卡，把会提议的近期情况写在存档里。"""
    rows = situation.fresh(app, res.get("situation"), app.board.read())
    return "\n\n### 会提议记下的近期情况\n" + "\n".join(f"- {x['内容']}（到 {x['截止']}）：{x['依据']}" for x in rows) if rows else ""


def preplan(app: App, new: list[dict]) -> None:
    """开着「预出 plan」时，逐张给新建议出 plan。哪张没出成都不影响简报。"""
    if not app.cfg["preplan"] or not app.agent.enforces_caps:      # 不能执行的 Agent 预出了也没法直接执行
        return
    begin = time.monotonic()
    for i, x in enumerate(new):
        if time.monotonic() - begin >= PREPLAN_SECONDS:
            log(f"预出 plan 已满 {PREPLAN_SECONDS // 60} 分钟，剩下 {len(new) - i} 张拖了再出")
            return
        if r := flow.preplan(app, x["id"]):
            x["plan"] = r


def _notices(app: App) -> Path:
    return app.home / "state" / "notices.json"


def upgrade_notice(app: App) -> str:
    """从没有「预出 plan」的版本升级上来的，在第一份简报里说明一次。发出去了才算说过；新装的和已关掉的不用说。"""
    seen = config.read_json(_notices(app), {})
    if "preplan" in seen:
        return ""
    if not _state(app).exists() or not app.cfg["preplan"] or not app.agent.enforces_caps:
        config.write_json(_notices(app), {**seen, "preplan": "不用提醒"})
        return ""
    return ("新建议现在会先备好 plan：**带 📋 的卡拖到「交给 agent」就直接执行**，不再先出方案给你审；写了「我的反馈」再拖，也是带着反馈直接执行。"
            "想保持原来的流程，在 Claude Code 里运行 /foreman:setup 关掉预出 plan")


# ---------------------------------------------------------------- 主流程
def once(app: App, *, dry: bool = False, since: datetime | None = None, material: Path | None = None,
         wait=None, entry: dict | None = None, now_: bool = False) -> brief.Note:
    """entry：节奏里的哪一份（内容设置不同），不给就用通用设置。now_：到点的简报，免打扰时段也照发。
    dry：只生成预览，不写看板、不推送、不推进时间窗。material：用已有的材料目录重新提炼。"""
    jobs = autorun.Jobs()
    try:
        return _once(app, jobs, dry, since, material, wait, entry, now_)
    finally:
        jobs.close()


def _once(app: App, jobs: autorun.Jobs, dry: bool, since: datetime | None, material: Path | None, wait, entry: dict | None, now_: bool) -> brief.Note:
    now = datetime.now().replace(microsecond=0)
    app, base = copy.copy(app), app.cfg["brief"]
    app.cfg, app.base_brief = {**app.cfg, "brief": rhythm.content(base, entry)}, base
    notice = "" if dry else upgrade_notice(app)       # 要在写入本次状态之前判断是不是老用户
    if material:
        meta = config.read_json(material / "来源.json", {})
        g = {"got": meta.get("got") or {}, "failed": meta.get("failed") or {}, "start": datetime.fromisoformat(meta["start"]) if meta.get("start") else now, "shared": {}}
        day = material
    else:
        day = app.home / "data" / (f"{now:%Y-%m-%d}" + ("_预览" if dry else ""))
        if day.exists() and any(day.iterdir()):       # 同一天重跑：旧的保留，新的另起目录
            day = day.with_name(f"{day.name}_{now:%H%M%S}")
        day.mkdir(parents=True, exist_ok=True)
        g = gather(app, now, day, since, wait)
        config.write_json(day / "来源.json", {"got": g["got"], "failed": g["failed"], "start": g["start"].isoformat(), "end": now.isoformat()})
    release = "" if dry else upgrade.notice(app.agent, now)
    if release and config.read_json(_notices(app), {}).get("release") == release:
        release = ""                                  # 每个版本只提一次
    names = {s.name: s.title for s in sources.BUILTIN}
    log(f"采集完成（{'预览，' if dry else ''}{day.name}）：" + "，".join(f"{names[k]} {v}" for k, v in g["got"].items()))
    cards = learn.others(app.board.read())
    res = distill(app, day, g["start"], now, list(g["got"]), list(g["failed"]), cards)
    show_self = "self" in app.cfg["brief"]["sections"]
    if not dry and show_self:                         # 上一份没展示的，这里一起核实后展示
        have = {(s.get("原消息id") or s.get("事项")) for s in res.get("self") or []}
        res["self"] = [s for s in config.read_json(_carry(app), {}).get("self") or [] if (s.get("原消息id") or s.get("事项")) not in have] + (res.get("self") or [])
    kept, dropped, reminded = verify(app, res, now, g["shared"])
    pending, late = waiting.refresh(app, res, now, g["shared"])
    again = still_open(app, now, g["shared"], set(reminded)) if show_self and (entry or {}).get("still_open") else []

    warnings: list[str] = []
    auto = app.cfg["brief"]["auto"] and "new" in app.cfg["brief"]["sections"] and app.agent.enforces_caps      # 不展示新建议的那份不动手，否则结果没处汇报
    data = _preview(app, res, cards) if dry else apply(app, res, app.board.read(), now, g["got"])
    if not dry:                                       # 看板已写入：先记下时间窗，后面再失败重试也不会重复建卡
        st = config.read_json(_state(app), {})
        config.write_json(_state(app), {"sources": {**st.get("sources", {}), **{k: now.isoformat() for k in g["got"]}}, "last_dir": str(day), "last_ok": now.isoformat()})
        waiting.save(app, pending)
        for f in g["shared"].get("commit", []):       # 来源自己要记的进度（如表格的快照），同样到这一步才算数
            f()
        try:
            rv = ledger.review(app)
            gone = set(rv["gone"])
            data["merged"] = [{"标题": t, "id": k, "并入": list(xs), "说明": "并入了 " + "、".join(f"「{x}」" for x in xs)} for k, t, xs, _ in rv["merged"]]
            data["hints"] = [{"标题": t, "id": i, "说明": why} for i, t, why in rv["hints"]]
            data["overview"] = rv["overview"]
            mark_mail(data, res, g["got"])            # 要在去掉被合并的之前
            data["new"] = [x for x in data["new"] if x["id"] not in gone]
        except Exception as e:
            log(f"调度盘点失败：{e}")
            warnings.append("调度盘点失败：" + clip(str(e), 80))
        if auto:
            hand_over(app, data, kept)                # 上一份留下来的新建议，也在这里一起做
            mark_mail(data, res, g["got"])
            jobs.start(app, data["new"])
        else:
            preplan(app, data["new"])                 # 在合并重复之后：并掉的不白出
            hand_over(app, data, kept)
        try:
            data["learn"] = learn.weekly(app, now)
        except Exception as e:                        # 总结不出来不影响简报，下一份再试
            log(f"偏好总结失败：{type(e).__name__} {e}")
        try:
            data["situation"] = situation.propose(app, res.get("situation"), now)
        except Exception as e:
            log(f"近期情况没能提议：{type(e).__name__} {e}")
        jobs.wait()
    data.update(title=brief.title(entry, now), date=f"{now:%m-%d}", missing=[names[k] for k in g["failed"]], warnings=warnings, auto=auto and dry, notice=notice, release=release,
                self=[{"标题": s["事项"], "链接": s.get("链接"), "出处": s.get("出处"), "说明": s.get("简述"), "要点": s.get("要点")} for s in kept + again], waiting=late)
    note = brief.build(app, data)
    write(day / "简报.md", brief.as_text(note) + "\n\n---\n\n" + (res.get("brief") or "")
          + ("\n\n### 核实后去掉的「要你亲自处理」（上文如仍提到，以这里为准）\n" + "\n".join(f"- {n}：{w}" for n, w in dropped) if dropped else "")
          + _skipped(res) + (_found(app, res) if dry else ""))
    if dry:
        return note
    config.write_json(app.home / "state" / "last_brief.json", data)
    if (entry or {}).get("empty") == "skip" and not data["missing"] and not notice and not data.get("learn") and not data.get("situation") and not any(data.get(k) for k in app.cfg["brief"]["sections"] if k != "overview"):
        log(f"「{entry['name']}」没有内容，按设置不发")
    elif app.notifier.send(note, now=now_):           # 真的发出去了才算提醒过
        jobs.shown = True
        if notice:
            config.write_json(_notices(app), {**config.read_json(_notices(app), {}), "preplan": now.isoformat()})
        if release:
            config.write_json(_notices(app), {**config.read_json(_notices(app), {}), "release": release})
        cut = f"{now - timedelta(days=REMIND_DAYS):%Y-%m-%d}"
        old = {k: v for k, v in config.read_json(_reminded(app), {}).items() if v["date"] >= cut}
        if show_self:
            config.write_json(_reminded(app), {**old, **reminded})
        if "waiting" in app.cfg["brief"]["sections"]:
            waiting.reminded(app, late, now)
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


def run_due(app: App, sleep=time.sleep) -> int:
    """定时入口，每分钟一次：补发免打扰期间攒下的通知，再看有没有到点的简报。"""
    app.notifier.flush()
    got = clock.due_briefs(app.cfg)
    for at, entry in got:
        log(f"到点：{entry['name']}（{at:%m-%d %H:%M}）")
        run(app, sleep=sleep, entry=entry)
    return len(got)


def run(app: App, since: datetime | None = None, sleep=time.sleep, entry: dict | None = None) -> bool:
    """定时入口：失败隔一会儿重试，最后仍失败才通知。"""
    lock = app.os.try_lock(app.home / "state" / "collect.lock")
    if not lock:
        log("已有一次采集在跑，这次跳过")
        return False
    try:
        r = app.cfg["collect_retry"]
        for i in range(1, r["times"] + 1):
            try:
                if entry and entry.get("kind") == "recap":
                    recap.once(app, entry, now_=True)
                else:
                    once(app, since=since, wait=sleep, entry=entry, now_=bool(entry))
                return True
            except Exception as e:
                log(f"第 {i} 次采集失败：{type(e).__name__} {e}")
                if i == r["times"]:
                    app.notify(title=f"⚠️ {(entry or rhythm.DAILY)['name']}没有出来", body=clip(str(e), 150), kind="err", how=f"已重试 {i} 次；在 Claude 里运行 /foreman:setup 说「简报没出来」来排查")
                    return False
                sleep(r["wait_seconds"])
        return False
    finally:
        lock.close()
