"""在等别人：你在聊天里提的请求，对方还没答复的。只提醒你，不代你去催。

没说时间的：过几个工作日（waiting_days）还没回就提一次；对话里说了排期或回复时间的：过了那天再提。
回没回由每天的提炼读内容判断，对方只是说过话不算；程序只另认一种：没说时间的，对方在原消息上回过表情就算回了。
状态在 state/waiting.json：{原消息 id: {事项, 对方, 原话, 发出, 到期, 链接, 提醒, 结束}}。
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

from .. import config
from ..sources.base import Ctx
from ..sources.feishu_chat import FeishuChat, sent_at
from ..util import log, redact
from .app import App

KEEP_DAYS, MAX_DUE_DAYS = 30, 60


def _file(app: App):
    return app.home / "state" / "waiting.json"


def load(app: App) -> dict:
    return config.read_json(_file(app), {})


def on(app: App) -> bool:
    return app.cfg["waiting_days"] > 0


def listing(app: App) -> list[dict]:
    """给提炼看的：还没了结的。"""
    return [{"id": k, **{f: v.get(f) or "" for f in ("事项", "对方", "原话", "发出", "到期")}} for k, v in load(app).items() if not v.get("结束")]


def workdays_after(day: date, n: int) -> date:
    """n 个工作日之后；只跳过周末，不认识节假日。"""
    while n > 0:
        day += timedelta(days=1)
        n -= day.weekday() < 5
    return day


def _due(s, start: date) -> str:
    try:
        d = date.fromisoformat(str(s))
    except ValueError:
        return ""
    return f"{d}" if start <= d <= start + timedelta(days=MAX_DUE_DAYS) else ""


def is_due(v: dict, today: date, days: int) -> bool:
    if v.get("提醒") or v.get("结束"):
        return False
    return f"{today}" > v["到期"] if v.get("到期") else today >= workdays_after(date.fromisoformat(v["发出"][:10]), days)


def refresh(app: App, res: dict, now: datetime, shared: dict) -> tuple[dict, list[dict]]:
    """并进这次提炼的结果，再核实到时间的。返回（新状态, 要提醒的）；不落盘，由调用方在看板写入后保存。"""
    if not on(app):
        return {}, []
    today, chat = now.date(), FeishuChat()
    ctx = Ctx(now, now, app.home, app.cfg, {}, app.agent, shared, time.monotonic() + 600)
    cut = f"{today - timedelta(days=KEEP_DAYS)}"
    st = {k: dict(v) for k, v in load(app).items() if max(v["发出"][:10], v.get("到期") or "") >= cut}
    for u in res.get("waiting_update") or []:
        v = st.get(u.get("id"))
        if not v or v.get("结束"):
            continue
        if u.get("已回") is True:
            v["结束"] = f"{today}"
        elif (due := _due(u.get("到期"), today)) and due != v.get("到期"):
            v.update(到期=due, 提醒="")               # 改了时间：到新的那天再提一次
    for x in res.get("waiting") or []:
        mid = str(x.get("原消息id") or "").strip()
        if not mid.startswith("om_") or mid in st or not x.get("事项"):
            continue
        try:
            ask = chat.find(ctx, mid)
            if not ask or (ask.get("sender") or {}).get("id") != ctx.me():      # 不是你发的，就不是你在等
                continue
            st[mid] = {"事项": redact(str(x["事项"]))[:40], "对方": redact(str(x.get("对方") or ""))[:20],
                       "原话": redact(str(ask.get("content") or ""))[:200], "发出": ask["create_time"][:16],
                       "到期": _due(x.get("到期"), sent_at(ask).date()), "链接": ask.get("message_app_link") or "", "提醒": "", "结束": ""}
        except Exception as e:
            log(f"核实「{x['事项']}」是不是你发的，没成功：{e}")
    out = []
    for mid, v in st.items():
        if not is_due(v, today, app.cfg["waiting_days"]):
            continue
        try:
            ask = chat.find(ctx, mid)
            if not ask or (not v.get("到期") and chat.reacted(ctx, ask)):
                v["结束"] = f"{today}"
                continue
        except Exception as e:                        # 核实不了就先不提，下一份再看
            log(f"核实「{v['事项']}」有没有回表情失败，这次不提：{e}")
            continue
        who = v["对方"] or "对方"
        why = f"说好 {v['到期'][5:]} 前，还没看到结果" if v.get("到期") else f"{v['发出'][5:10]} 问的，还没看到答复"
        out.append({"mid": mid, "标题": v["事项"], "链接": v["链接"], "说明": f"{who}：{why}"})
    return st, out


def save(app: App, st: dict) -> None:
    if on(app):
        config.write_json(_file(app), st)


def reminded(app: App, rows: list[dict], now: datetime) -> None:
    """通知真的发出去了才算提醒过。"""
    st = load(app)
    for x in rows:
        if x["mid"] in st:
            st[x["mid"]]["提醒"] = f"{now:%Y-%m-%d}"
    if rows:
        config.write_json(_file(app), st)
