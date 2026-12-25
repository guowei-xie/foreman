"""人工接管与交还。

接管：卡片标「人工接管中」，后台不再碰它。没用命令、直接打开会话的，检测到后同样算接管（自动接管），
      会话关掉时自动恢复原状；用命令接管的必须用命令交还。
取消：误接管时恢复原状，后台不运行。
交还：done 整理产物并交付 / continue 按你改的继续执行 / replan 重新出 plan。
      后台从原会话分出新会话继续，所以不必先关窗口，也不会两边同时写一个会话。
"""
from __future__ import annotations

import time
from datetime import datetime

from .. import rhythm
from ..boards.base import LANE_AGENT, LANE_DONE, LANE_ME, LANE_SUGGEST, P_TAKEN
from ..prompts import fill
from ..util import log
from .app import App

MODES = {"done": "已完成，整理产物并交付", "continue": "按你改的继续执行", "replan": "重新出 plan"}
PRODUCT = "产物.html"
NEXT = "你正在接管：做完后用 /foreman:handback 交还"


class Refused(Exception):
    """不能接管 / 交还，原因给用户看。"""


def _mark(app: App, card: dict, st: dict, auto: bool, where: str = "") -> None:
    st["takeover"] = {"at": time.time(), "auto": auto, "lane": card.get("状态") if card.get("状态") != LANE_AGENT else LANE_DONE if st.get("phase") == "done" else LANE_ME,
                      "progress": card.get("进度"), "next": card.get("下一步")}
    if st.get("preplan"):
        st["preplan"]["taken"] = True                 # 你在会话里聊过：之后不再自动并入别的卡
    app.save(card["id"], st)
    app.board.update(card["id"], {"状态": LANE_ME, "进度": P_TAKEN,
                                  "下一步": f"会话正在{where}打开着，后台已暂停；关掉会话或用 /foreman:handback 交还后继续" if auto else NEXT})
    log(f"{card['id']} {'检测到会话被打开，自动' if auto else ''}转为人工接管")


def _restore(app: App, cid: str, st: dict) -> None:
    """撤掉接管，卡片回到接管前的泳道和进度。"""
    t = st.pop("takeover")
    app.save(cid, st)
    try:
        app.board.update(cid, {"状态": t["lane"], "进度": t["progress"], "下一步": t.get("next")})
    except Exception:
        st["takeover"] = t
        app.save(cid, st)
        raise


def cancel(app: App, cid: str) -> dict:
    """误接管时用：恢复原状，后台不会因此运行。"""
    lock = app.card_lock(cid)
    if not lock:
        raise Refused("后台正在处理这张卡，请稍后再试")
    try:
        card, st = _card(app, cid), app.state(cid)
        if not st.get("takeover"):
            raise Refused("这张卡不在人工接管中")
        t = st["takeover"]
        if app.agent.occupied().get(st.get("session") or "") and t["lane"] == LANE_ME:
            raise Refused("这张卡的会话还开着，会被再次识别为接管。请先关掉会话再取消")
        _restore(app, cid, st)
        log(f"{cid} 已取消接管")
        return {"标题": card["标题"], "泳道": t["lane"], "进度": t["progress"]}
    finally:
        lock.close()


def blocks(app: App, card: dict, st: dict) -> bool:
    """卡片被拖进「交给 agent」时：接管中就退回去；会话正开着则按接管处理。"""
    if st.get("handback"):
        return False                                  # 已交还：会从会话分出新的，开着也不冲突
    if st.get("takeover"):
        app.board.update(card["id"], {"状态": LANE_ME, "进度": P_TAKEN, "下一步": "还在人工接管中：先用 /foreman:handback 交还，再继续"})
        return True
    where = app.agent.occupied().get(st.get("session") or "")
    if not where:
        return False
    _mark(app, card, st, True, where)
    app.notify(title="⏸ 已暂停：会话开着", body=f"这张卡的会话正在{where}打开着，后台先不动它。", sub=card["标题"][:40], kind="me", card=card["id"],
               focus="**要你做**：关掉（桌面端里归档）那个会话后再拖一次，或在里面运行 /foreman:handback 交还。")
    return True


def watch(app: App, cards: list[dict]) -> None:
    """每轮检查：等你处理的卡被直接打开 → 标接管；自动接管的会话关掉 → 恢复；接管太久 → 提醒一次。"""
    states = app.states()
    if not any(s.get("session") for s in states.values()):
        return
    opened = app.agent.occupied()
    for c in cards:
        st = states.get(c["id"]) or {}
        if c["搁置/归档"] or not st.get("session"):
            continue
        t, where = st.get("takeover"), opened.get(st["session"])
        if not ((not t and where and c.get("状态") == LANE_ME) or t):
            continue
        lock = app.card_lock(c["id"])
        if not lock:
            continue
        try:
            st = app.state(c["id"])
            t = st.get("takeover")
            if not t and where and not st.get("handback"):
                _mark(app, c, st, True, where)
            elif t and t["auto"] and not where:
                _restore(app, c["id"], st)
                log(f"{c['id']} 会话已关闭，恢复为「{t['progress']}」")
            elif t and not t.get("reminded") and time.time() - t["at"] > app.cfg["takeover_remind_hours"] * 3600:
                t["reminded"] = True
                app.save(c["id"], st)
                app.notify(title="⏰ 还在人工接管中", body=f"已经超过 {app.cfg['takeover_remind_hours']} 小时，后台一直停着没动它。", sub=c["标题"][:40],
                           kind="me", how="做完了就用 /foreman:handback 交还", card=c["id"])
        except Exception as e:
            log(f"{c['id']} 检查接管状态失败：{e}")
        finally:
            lock.close()


def _card(app: App, cid: str) -> dict:
    c = next((x for x in app.board.read() if x["id"] == cid), None)
    if not c:
        raise Refused(f"看板上没有这张卡：{cid}")
    return c


def listing(app: App, everything: bool = False) -> list[dict]:
    states, opened, out = app.states(), app.agent.occupied(), []
    for c in app.board.read():
        st = states.get(c["id"]) or {}
        if not st.get("session") or (c["搁置/归档"] and not everything):
            continue
        f, d = app._sf(c["id"]), app.work(c["id"], st)
        plans = sorted(d.glob("plan_v*.md"), key=lambda p: int("".join(filter(str.isdigit, p.stem)) or 0))
        out.append({"id": c["id"], "标题": c["标题"], "泳道": c.get("状态"), "进度": c.get("进度"), "下一步": c.get("下一步"),
                    "最近活动": f"{datetime.fromtimestamp(f.stat().st_mtime):%m-%d %H:%M}", "接管中": bool(st.get("takeover")),
                    "正在运行": app.running_file(c["id"]).exists(), "打开于": opened.get(st["session"], ""), "会话": st["session"],
                    "目录": str(d), "链接": app.board.url(c["id"]), "plan": str(plans[-1]) if plans else "",
                    "产物": str(d / PRODUCT) if (d / PRODUCT).exists() else ""})
    order = {LANE_ME: 0, LANE_AGENT: 1, LANE_DONE: 2, LANE_SUGGEST: 3}
    return sorted(out, key=lambda x: (order.get(x["泳道"], 9), x["最近活动"]))


def show(app: App, cid: str, what: str) -> dict:
    """在浏览器里打开产物，或打开看板上的这张卡。"""
    if what == "board":
        url = app.board.url(cid)
    else:
        f = app.work(cid, app.state(cid)) / PRODUCT
        if not f.exists():
            raise Refused(f"这张卡还没有{PRODUCT}")
        url = f.resolve().as_uri()
    return {"已打开": app.os.open_url(url), "地址": url}


def take(app: App, cid: str, *, stop: bool = False, where: str | None = None, open_: bool = True) -> dict:
    lock = app.card_lock(cid)
    if not lock:
        if not stop:
            raise Refused("后台正在处理这张卡。可以等它结束，或者停止后接管（加 --stop，已做的部分会保留在会话里）")
        lock = _stop(app, cid)
    try:
        card, st = _card(app, cid), app.state(cid)
        if not st.get("session"):
            raise Refused("这张卡还没有会话（还没交给过 agent），没什么可接管的")
        if st.get("takeover"):
            st["takeover"]["auto"] = False
            app.save(cid, st)
            app.board.update(cid, {"下一步": NEXT})
        else:
            st.pop("handback", None)
            _mark(app, card, st, False)
        st = app.state(cid)
    finally:
        lock.close()
    cwd, where = app.cwd(st), where or app.agent.host()
    at = app.agent.open_session(st["session"], cwd, where) if open_ else ""
    return {"标题": card["标题"], "会话": st["session"], "已打开": bool(at), "打开在": at, "位置": where, "手动打开": app.agent.manual_open(st["session"], cwd),
            "目录": str(app.work(cid, st))}


def _stop(app: App, cid: str):
    flag = app.stop_file(cid)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.touch()
    try:
        for _ in range(60):
            if lock := app.card_lock(cid):
                return lock
            f = app.running_file(cid)
            if f.exists():
                try:
                    from ..config import read_json
                    app.os.kill_tree(int(read_json(f, {})["pid"]))
                except (KeyError, ValueError, OSError):
                    pass
            time.sleep(1)
        raise Refused("一分钟内没能停下来，请稍后再试")
    finally:
        flag.unlink(missing_ok=True)


def stopped(app: App, card: dict, st: dict) -> None:
    """后台被要求停下：保留会话，直接转为接管。"""
    st["phase"] = "error"
    st["session"] = (st.get("attempt") or {}).pop("session", None) or st.get("session")   # 交还后分出的新会话也能接管
    card = {**card, "状态": LANE_ME, "进度": "出错", "下一步": "已停止：拖回「交给 agent」从中断处继续"}
    _mark(app, card, st, False)


def find(app: App, session: str) -> str | None:
    """按会话 ID 找卡片（在被接管的会话里直接运行交还命令时用）。"""
    return next((cid for cid, st in app.states().items() if session and st.get("session") == session), None)


def give_back(app: App, cid: str, mode: str, note: str = "") -> dict:
    if mode not in MODES:
        raise Refused(f"交还方式只能是：{'、'.join(MODES)}")
    lock = app.card_lock(cid)
    if not lock:
        raise Refused("后台正在处理这张卡，现在不能交还")
    try:
        card, st = _card(app, cid), app.state(cid)
        if not st.get("takeover"):
            raise Refused("这张卡不在人工接管中，不用交还")
        if mode == "continue" and card.get("类型") == "代码" and not app.cfg["repos"]:
            raise Refused("这是代码类任务，但没有登记代码仓库，后台不能继续执行")
        t = st.pop("takeover")
        st["handback"] = {"mode": mode, "note": note}
        if (st.get("attempt") or {}).get("kind") == "publish":
            st.pop("attempt")                         # 接管前没送达的旧结果作废，以交还后的为准
        app.save(cid, st)
        try:
            app.board.update(cid, {"状态": LANE_AGENT, "进度": None, "下一步": f"已交还（{MODES[mode]}），等后台接手"})
        except Exception:
            st.pop("handback")
            st["takeover"] = t
            app.save(cid, st)
            raise
        log(f"{cid} 已交还：{mode}")
        return {"标题": card["标题"], "方式": MODES[mode],
                "接手": "免打扰或暂停结束后接手" if rhythm.quiet(app.cfg["rhythm"], datetime.now()) else f"{max(1, round(app.cfg['poll_seconds'] / 60)) + 1} 分钟内接手"}
    finally:
        lock.close()


def instruction(app: App, card: dict, st: dict, back: dict, fb: str) -> tuple[str, str]:
    """交还后给 agent 的指令：(kind, prompt)。"""
    from .flow import exec_rules
    note = "\n".join(x for x in (back.get("note"), fb) if x)
    lead = ("用户刚才人工接管了这个会话，上面有他和你的对话、可能还有他直接改过的文件。现在他把任务交还给你，"
            "一切以接管期间的最新结论和文件现状为准；和之前的 plan 不一致的，听接管期间的。"
            + (f"\n用户交还时补充：{note}" if note else "") + "\n\n")
    if back["mode"] == "replan":
        return "revise", lead + "请按最新情况重新出一版 plan，先不要执行。" + fill("plan_format")
    if back["mode"] == "done":
        return "exec", lead + ("工作已经由用户完成，不要再做新的改动。只做收尾：核对产物目录里的文件，没有 产物.html 就根据接管期间的结论写一份，"
                               "已有的只在和最终结论不一致时更新，然后按格式交付。") + exec_rules(app, card, st)
    return "exec", lead + "请从现在的进度继续执行到交付，用户已经做完的部分不要重做。" + exec_rules(app, card, st)
