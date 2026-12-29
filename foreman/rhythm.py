"""节奏：什么时候出哪份简报、什么时候别打扰。

系统里只注册「每分钟检查一次」，到没到点全部在这里按规则算；改节奏只改配置，不动系统设置。
规则由外壳里的 Agent 把用户的话翻译成下面的字段，这里负责校验、说成人话、列出接下来几次。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

DEFAULT_NAME = "每日简报"
DAILY = {"name": DEFAULT_NAME, "at": ["08:30"], "weekdays": [1, 2, 3, 4, 5]}
CONTENT = ("sections", "detail", "max_new", "preference", "auto")          # 每份可以单独改，没写就用 brief 里的
FIELDS = {"name", "kind", "at", "weekdays", "month_days", "every_weeks", "from", "until", "empty", "still_open", "days", *CONTENT}
KINDS = {"brief": "采集新消息，出简报", "recap": "回顾：汇总最近几天，不重新采集"}
FRESH = timedelta(minutes=15)
WEEK = "一二三四五六日"


# ---------------------------------------------------------------- 解析与校验
def minutes(s) -> int:
    try:
        h, m = str(s).split(":")
        h, m = int(h), int(m)
    except ValueError:
        h = -1
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"时间要写成 HH:MM，如 08:30：{s}")
    return h * 60 + m


def day(s) -> date:
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        raise ValueError(f"日期要写成 2026-01-15：{s}") from None


def _known(d: dict, allowed: set, what: str) -> None:
    if not isinstance(d, dict) or set(d) - allowed:
        raise ValueError(f"{what}里有不认识的内容：{sorted(set(d) - allowed) if isinstance(d, dict) else d}；可用：{sorted(allowed)}")


def _ints(v, ok, msg: str) -> None:
    if not isinstance(v, list) or not v or any(type(x) is not int or not ok(x) for x in v):
        raise ValueError(msg)


def _weekdays(d: dict) -> None:
    if "weekdays" in d:
        _ints(d["weekdays"], lambda x: 1 <= x <= 7, "weekdays 用 1~7 表示周一到周日，不能为空")


def validate(r: dict) -> None:
    _known(r, {"briefs", "quiet", "pause"}, "rhythm ")
    names = [b.get("name") for b in r["briefs"] if isinstance(b, dict)]
    if len(set(names)) != len(names):
        raise ValueError("每份简报的名字不能重复")
    for b in r["briefs"]:
        _known(b, FIELDS, "简报设置")
        name = b.get("name")
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 12:
            raise ValueError("每份简报都要有名字（name），12 字以内")
        if not isinstance(b.get("at"), list) or not b["at"]:
            raise ValueError(f"「{name}」要写几点出：at 是列表，如 [\"08:30\"]")
        for t in b["at"]:
            minutes(t)
        _weekdays(b)
        if "month_days" in b:
            _ints(b["month_days"], lambda x: x != 0 and -31 <= x <= 31, "month_days 用 1~31，-1 表示当月最后一天")
        n = b.get("every_weeks", 1)
        if type(n) is not int or not 1 <= n <= 52:
            raise ValueError("every_weeks 是隔几周一次，1~52")
        if n > 1 and not b.get("from"):
            raise ValueError("every_weeks 要配合 from（从哪一周开始算，如 2026-01-15）")
        for k in ("from", "until"):
            if b.get(k):
                day(b[k])
        if b.get("kind", "brief") not in KINDS:
            raise ValueError(f"kind 只能是 {list(KINDS)}")
        if b.get("empty", "send") not in ("send", "skip"):
            raise ValueError("empty 只能是 send（没内容也报平安）或 skip（没内容就不发）")
        d = b.get("days", 7)
        if type(d) is not int or not 1 <= d <= 30:
            raise ValueError("days 是回顾最近几天，1~30（材料只保留 30 天）")
        if not isinstance(b.get("still_open", False), bool):
            raise ValueError("still_open 只能是 true 或 false")
    for q in r["quiet"]:
        _known(q, {"from", "to", "weekdays"}, "免打扰时段")
        if minutes(q.get("from")) == minutes(q.get("to")) and q.get("from") != "00:00":
            raise ValueError("免打扰的起止时间不能相同；整天用 00:00 到 00:00")
        _weekdays(q)
    for p in r["pause"]:
        _known(p, {"from", "to", "only"}, "暂停")
        if p.get("only", "briefs") != "briefs":
            raise ValueError("only 只能是 briefs（只停简报，看板照常）；全停就不写")
        if p.get("to") and day(p["to"]) < day(p.get("from")):
            raise ValueError("暂停的结束日期早于开始日期")
        day(p.get("from"))


def content(brief: dict, entry: dict | None) -> dict:
    """这一份简报实际用的内容设置。"""
    return {**brief, **{k: entry[k] for k in CONTENT if entry and k in entry}}


# ---------------------------------------------------------------- 计算
def on_day(b: dict, d: date) -> bool:
    if b.get("from") and d < day(b["from"]) or b.get("until") and d > day(b["until"]):
        return False
    if "weekdays" in b and d.isoweekday() not in b["weekdays"]:
        return False
    if "month_days" in b:                             # 和 weekdays 同写时要都满足，可以表达「每月第一个周一」
        left = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - d).days
        if d.day not in b["month_days"] and -left not in b["month_days"]:
            return False
    n = b.get("every_weeks", 1)
    if n > 1:
        start = day(b["from"])
        return ((d - (start - timedelta(days=start.weekday()))).days // 7) % n == 0
    return True


def paused(r: dict, d: date, board: bool = False) -> bool:
    """board：问的是看板任务和通知，只停简报的不算。"""
    return any(not (board and p.get("only")) and day(p["from"]) <= d and (not p.get("to") or d <= day(p["to"])) for p in r["pause"])


def occurrences(r: dict, after: datetime, until: datetime) -> list[tuple[datetime, dict]]:
    """(after, until] 之间该出的简报，按时间排。"""
    out, d = [], after.date()
    while d <= until.date():
        if not paused(r, d):
            for b in r["briefs"]:
                if on_day(b, d):
                    for t in dict.fromkeys(minutes(t) for t in b["at"]):
                        at = datetime(d.year, d.month, d.day, t // 60, t % 60)
                        if after < at <= until:
                            out.append((at, b))
        d += timedelta(days=1)
    return sorted(out, key=lambda x: x[0])


def upcoming(r: dict, now: datetime, n: int = 6, days: int = 400) -> list[tuple[datetime, dict]]:
    out, a, end = [], now, now + timedelta(days=days)
    while len(out) < n and a < end:
        b = a + timedelta(days=7)
        out += occurrences(r, a, b)
        a = b
    return out[:n]


def due(r: dict, checked: datetime, now: datetime) -> list[tuple[datetime, dict]]:
    """距上次检查以来到点的。刚到点的都出；电脑睡过去错过的，只补当天最近的一份。"""
    got = occurrences(r, checked, now)
    fresh = [x for x in got if now - x[0] <= FRESH]
    return fresh or [x for x in got if x[0].date() == now.date()][-1:]


def quiet(r: dict, now: datetime) -> bool:
    """现在是不是免打扰（含暂停）。跨夜的时段算在开始那天。"""
    if paused(r, now.date(), board=True):
        return True
    t = now.hour * 60 + now.minute
    for q in r["quiet"]:
        a, b, days = minutes(q["from"]), minutes(q["to"]), q.get("weekdays") or list(range(1, 8))
        today, yday = now.isoweekday() in days, (now - timedelta(days=1)).isoweekday() in days
        if (today and a <= t < b) if a < b else (today and t >= a or yday and t < b):
            return True
    return False


# ---------------------------------------------------------------- 说成人话
def _week(ds: list[int]) -> str:
    ds = sorted(set(ds))
    if ds == list(range(1, 8)):
        return "每天"
    if ds == [1, 2, 3, 4, 5]:
        return "周一到周五"
    return "每周" + "、".join(WEEK[d - 1] for d in ds)


def when(b: dict) -> str:
    parts = []
    if b.get("every_weeks", 1) > 1:
        parts.append(f"每 {b['every_weeks']} 周一次（从 {b['from']} 那周算起）")
    if "month_days" in b:
        parts.append("每月 " + "、".join("最后一天" if d == -1 else f"倒数第 {-d} 天" if d < 0 else f"{d} 号" for d in b["month_days"])
                     + ("且是" if "weekdays" in b else ""))
    if "weekdays" in b:
        parts.append(_week(b["weekdays"]))
    elif "month_days" not in b:
        parts.append("每天")
    parts.append("、".join(b["at"]))
    if b.get("from") and b.get("every_weeks", 1) == 1:
        parts.append(f"（{b['from']} 起）")
    if b.get("until"):
        parts.append(f"（到 {b['until']} 为止）")
    return " ".join(parts)


def describe(cfg: dict, now: datetime | None = None, n: int = 6) -> list[str]:
    from .config import SECTIONS
    now, r, out = now or datetime.now(), cfg["rhythm"], []
    for b in r["briefs"]:
        c = content(cfg["brief"], b)
        if b.get("kind") == "recap":
            what = f"回顾最近 {b.get('days', 7)} 天，{c['detail']}"
        else:
            what = f"{c['detail']}，" + ("全部板块" if set(c["sections"]) == set(SECTIONS) else "只有：" + "、".join(SECTIONS[s] for s in c["sections"]))
            what += "，新建议直接执行" if c["auto"] and "new" in c["sections"] else ""
            what += "，早先提醒过但还没处理的再提一次" if b.get("still_open") else ""
        out.append(f"简报「{b['name']}」：{when(b)}；{what}" + ("；没内容就不发" if b.get("empty") == "skip" else ""))
    if not r["briefs"]:
        out.append("没有设置任何简报")
    out.append(f"看板：每 {max(1, round(cfg['poll_seconds'] / 60))} 分钟看一次")
    for q in r["quiet"]:
        all_day = q["from"] == q["to"]
        out.append(f"免打扰：{_week(q.get('weekdays') or list(range(1, 8)))} " + ("全天" if all_day else f"{q['from']} 到{'次日 ' if minutes(q['to']) <= minutes(q['from']) else ' '}{q['to']}")
                   + "（不启动新任务，通知留到结束后再发；设定好时间的简报照发）")
    for p in r["pause"]:
        if not p.get("to") or day(p["to"]) >= now.date():
            out.append(f"暂停：{p['from']} 起" + (f"到 {p['to']}（含）" if p.get("to") else "，直到你说恢复") + ("，不出简报，看板照常" if p.get("only") else "，不出简报、不启动任务"))
    nxt = upcoming(r, now, n)
    out.append("接下来：" + ("；".join(f"{t:%m-%d} 周{WEEK[t.weekday()]} {t:%H:%M} {b['name']}" for t, b in nxt) or "没有安排"))
    return out
