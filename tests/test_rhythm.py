import json
import sys
from datetime import datetime, timedelta

import pytest

from foreman import cli, config, osal, rhythm, setup
from foreman.core import brief, clock, collect, flow, usage
from foreman.core.app import App

from foreman.sources.feishu_chat import FeishuChat
from test_collect import RESULT, reply, srcs                 # noqa: F401

THU = datetime(2026, 1, 15)                                   # 周四
MORNING = {"name": "早报", "at": ["08:30"], "weekdays": [1, 2, 3, 4, 5]}
EVENING = {"name": "收尾", "at": ["18:30"], "weekdays": [1, 2, 3, 4, 5], "sections": ["self"], "empty": "skip"}


def at(s, d=THU):
    h, m = map(int, s.split(":"))
    return d.replace(hour=h, minute=m)


def R(*briefs, quiet=(), pause=()):
    r = {"briefs": list(briefs), "quiet": list(quiet), "pause": list(pause)}
    rhythm.validate(r)
    return r


def times(r, a=THU, days=31):
    return [f"{t:%m-%d %H:%M}" for t, _ in rhythm.occurrences(r, a, a + timedelta(days=days))]


def use(app, **r):
    config.update({"rhythm": r})
    return App(config.load(), board=app.board, notifier=app.notifier.inner, agent=app.agent)


# ---- 规则
@pytest.mark.parametrize("b,want", [
    ({"at": ["18:30", "08:30"]}, ["01-15 08:30", "01-15 18:30", "01-16 08:30"]),
    ({"at": ["09:00"], "month_days": [1, -1]}, ["01-31 09:00", "02-01 09:00"]),
    ({"at": ["09:00"], "weekdays": [1], "month_days": [1, 2, 3, 4, 5, 6, 7]}, ["02-02 09:00"]),
    ({"at": ["17:00"], "weekdays": [5], "every_weeks": 2, "from": "2026-01-14"}, ["01-16 17:00", "01-30 17:00", "02-13 17:00"]),
    ({"at": ["09:00"], "from": "2026-01-20", "until": "2026-01-21"}, ["01-20 09:00", "01-21 09:00"])])
def test_when(b, want):
    assert times(R({"name": "x", **b}))[:len(want)] == want


@pytest.mark.parametrize("bad", [
    {"briefs": [MORNING, MORNING]}, {"briefs": [{"name": "x", "at": []}]}, {"briefs": [{"name": "x", "at": ["8点"]}]},
    {"briefs": [{"name": "x", "at": ["08:00"], "cron": "* *"}]}, {"briefs": [{"name": "x", "at": ["08:00"], "every_weeks": 2}]},
    {"briefs": [{"name": "x", "at": ["08:00"], "sections": ["没有"]}]}, {"briefs": [{"name": "x", "at": ["08:00"], "month_days": [0]}]},
    {"briefs": [{"name": "x", "at": ["08:00"], "days": 90}]}, {"quiet": [{"from": "22:00", "to": "22:00"}]},
    {"pause": [{"from": "2026-02-10", "to": "2026-02-01"}]}, {"pause": [{"from": "明天"}]}])
def test_bad_rhythm_is_rejected(bad):
    with pytest.raises(ValueError):
        config.update({"rhythm": bad})
    assert config.raw() == {}


def test_old_single_time_becomes_one_brief():
    config.save({"brief": {"time": "09:10", "weekdays": [1, 3], "max_new": 3}})
    assert config.load()["rhythm"]["briefs"] == [{"name": "每日简报", "at": ["09:10"], "weekdays": [1, 3]}]
    config.update({"brief": {"detail": "简要"}})
    d = json.loads((config.home() / "config.json").read_text("utf-8"))
    assert d["brief"] == {"max_new": 3, "detail": "简要"} and d["rhythm"]["briefs"][0]["at"] == ["09:10"]
    with pytest.raises(ValueError, match="rhythm"):
        config.update({"brief": {"time": "10:00"}})


def test_quiet_and_pause():
    r = R(quiet=[{"from": "22:00", "to": "07:30", "weekdays": [1, 2, 3, 4, 5]}, {"from": "00:00", "to": "00:00", "weekdays": [7]}],
          pause=[{"from": "2026-01-20", "to": "2026-01-21"}])
    d = lambda n, s: rhythm.quiet(r, at(s, THU + timedelta(days=n)))
    assert [d(0, "21:59"), d(0, "22:00"), d(1, "07:29"), d(1, "07:30")] == [False, True, True, False]
    assert d(2, "06:00") and not d(2, "22:30"), "周五夜里延续到周六早上，周六夜里不算"
    assert d(3, "12:00") and d(5, "12:00") and d(6, "23:00") and not d(7, "12:00")
    assert "01-20 08:30" not in times(R(MORNING, pause=r["pause"])) and "01-22 08:30" in times(R(MORNING, pause=r["pause"]))

    only = R(MORNING, pause=[{"from": "2026-01-15", "only": "briefs"}])
    assert not rhythm.quiet(only, at("12:00")) and times(only) == [], "只停简报时看板照常"


# ---- 到点
def test_due_runs_once_and_catches_up_only_latest_today():
    r = R(MORNING, EVENING, {"name": "午间", "at": ["12:00"]})
    names = lambda a, b: [b_["name"] for _, b_ in rhythm.due(r, a, b)]
    assert names(at("08:29"), at("08:30")) == ["早报"] and names(at("08:30"), at("08:31")) == []
    assert names(at("08:00"), at("15:00")) == ["午间"], "睡过去错过两份，只补最近的"
    assert names(at("08:00"), at("07:00", THU + timedelta(days=1))) == [], "隔天不补前一天的"
    two = R(MORNING, {"name": "月报", "at": ["08:30"], "month_days": [15]})
    assert len(rhythm.due(two, at("08:29"), at("08:30"))) == 2, "同一时间的两份都出"


def test_first_check_never_replays(app):
    cfg = use(app, briefs=[MORNING]).cfg
    assert clock.due_briefs(cfg, at("09:00")) == [], "刚装好、刚升级时不补今天已过去的"
    assert clock.due_briefs(cfg, at("08:31", THU + timedelta(days=1)))[0][1]["name"] == "早报"
    assert clock.due_briefs(cfg, at("08:32", THU + timedelta(days=1))) == []


def test_poll_interval_and_quiet(app):
    cfg = {**use(app, quiet=[{"from": "22:00", "to": "07:00"}]).cfg, "poll_seconds": 300}
    t = at("10:00").timestamp()
    assert [clock.poll_due(cfg, t + s) for s in (0, 60, 240, 298, 360)] == [True, False, False, True, False]
    assert not clock.poll_due(cfg, at("23:00").timestamp())


@pytest.fixture
def quiet(monkeypatch):
    on = [True]
    monkeypatch.setattr(rhythm, "quiet", lambda r, now: on[0])
    return on


def test_notes_held_at_the_same_instant_are_all_kept(app, quiet, monkeypatch):
    monkeypatch.setattr(clock.time, "time_ns", lambda: 1_700_000_000_000_000_000)
    for t in "一二三":
        app.notify(title=t)
    quiet[0] = False
    assert app.notifier.flush() == 3 and [n.title for n in app.notifier.inner.sent] == ["一", "二", "三"]


def test_quiet_holds_notes_and_new_cards(app, card, quiet):
    app.notify(title="一")
    app.notifier.inner.ok = False
    app.notify(title="二")
    assert not app.notifier.inner.sent and flow.poll(app) == 0 and not app.agent.runs
    quiet[0] = False
    assert app.notifier.flush() == 0, "发不出去先留着"
    app.notifier.inner.ok = True
    app.notifier.inner.sent.clear()
    assert app.notifier.flush() == 2 and [n.title for n in app.notifier.inner.sent] == ["一", "二"] and app.notifier.flush() == 0


def test_running_card_finishes_then_stops_when_quiet_begins(app, card, monkeypatch):
    app.board.cards["r2"] = {**card, "标题": "第二张"}
    on = [False]
    monkeypatch.setattr(rhythm, "quiet", lambda r, now: on[0])
    app.agent.during = lambda: on.__setitem__(0, True)
    from conftest import PLAN
    app.agent.replies = [[PLAN]]
    assert flow.poll(app) == 1 and app.board.cards["r1"]["状态"] == "等我处理" and app.board.cards["r2"]["状态"] == "交给 agent"


def test_scheduled_brief_is_sent_even_when_quiet(app, srcs, quiet):
    reply(app)
    assert collect.run(app, entry={"name": "夜报", "at": ["23:00"]})
    assert "夜报" in app.notifier.inner.sent[0].title


# ---- 一天多份
def test_hidden_sections_go_to_the_brief_that_shows_them(app, srcs):
    app = use(app, briefs=[MORNING, EVENING])
    reply(app)
    collect.once(app, entry=EVENING)
    n = app.notifier.inner.sent[-1]
    assert "确认排期" in str(n.sections) and "写清单" not in str(n.sections) and "收尾" in n.title and n.sub == "要你处理 1"
    assert app.board.cards, "建议照常进看板"
    reply(app, {**RESULT, "new": [], "self": []})
    collect.once(app, entry=MORNING)
    n = app.notifier.inner.sent[-1]
    assert "写清单" in str(n.sections) and "确认排期" not in str(n.sections)
    reply(app, {**RESULT, "new": [], "self": []})
    collect.once(app, entry=MORNING)
    assert "写清单" not in str(app.notifier.inner.sent[-1].sections), "只转交一次"


def test_handed_over_suggestion_is_dropped_once_handled(app, srcs):
    app = use(app, briefs=[MORNING, EVENING])
    reply(app)
    collect.once(app, entry=EVENING)
    next(iter(app.board.cards.values()))["状态"] = "交给 agent"
    reply(app, {**RESULT, "new": [], "self": []})
    collect.once(app, entry=MORNING)
    assert "写清单" not in str(app.notifier.inner.sent[-1].sections)


def test_personal_items_survive_a_brief_without_that_section(app, srcs):
    only_new = {**MORNING, "sections": ["new"]}
    app = use(app, briefs=[only_new, EVENING])
    reply(app)
    collect.once(app, entry=only_new)
    assert "确认排期" not in str(app.notifier.inner.sent[-1].sections)
    reply(app, {**RESULT, "new": [], "self": []})
    collect.once(app, entry=EVENING)
    assert "确认排期" in str(app.notifier.inner.sent[-1].sections)


def test_empty_brief_can_stay_silent(app, srcs):
    app = use(app, briefs=[MORNING, EVENING])
    empty = {**RESULT, "new": [], "self": []}
    reply(app, empty, 3)
    collect.once(app, entry=EVENING)
    assert not app.notifier.inner.sent
    srcs[0].fail = True
    collect.once(app, entry=EVENING)
    assert "没取到" in str(app.notifier.inner.sent[-1].sections), "来源没取到不能当成没事"
    collect.once(app, entry=MORNING)
    assert len(app.notifier.inner.sent) == 2


def test_still_open_only_lists_verified(app, srcs, monkeypatch):
    now = f"{datetime.now():%Y-%m-%d}"
    config.write_json(app.home / "state" / "self_reminded.json", {
        k: {"事项": k, "date": d, "at": f"{d}T08:30:00"} for k, d in (("om_open", now), ("om_done", now), ("记忆里的", now), ("om_old", "2026-01-01"))})
    monkeypatch.setattr(FeishuChat, "find", lambda self, ctx, mid: {"message_id": mid, "message_app_link": "L"})
    monkeypatch.setattr(FeishuChat, "handled", lambda self, ctx, ask: "回复过" if ask["message_id"] == "om_done" else "")
    reply(app, {**RESULT, "self": []})
    s = str(collect.once(app, entry={**EVENING, "still_open": True}).sections)
    assert "om_open" in s and not any(x in s for x in ("om_done", "记忆里的", "om_old"))


def test_recap_reads_archive_and_leaves_board_alone(app):
    app.board.cards["r1"] = {"标题": "旧卡", "状态": "完成"}
    old, new = (app.home / "data" / f"{datetime.now() - timedelta(days=n):%Y-%m-%d}" for n in (20, 1))
    for d, t in ((old, "太早的"), (new, "昨天的")):
        d.mkdir(parents=True)
        (d / "简报.md").write_text(t, "utf-8")
    app.agent.replies = [["===JSON===\n" + json.dumps({"overview": "忙测试", "done": [{"标题": "清单", "id": "r1", "说明": "已交"}], "open": [], "next": [{"标题": "x", "id": "编的"}]}) + "\n===END==="]]
    before = json.dumps(app.board.cards)
    assert collect.run(app, entry={"name": "周回顾", "kind": "recap", "at": ["17:00"], "days": 7})
    n = app.notifier.inner.sent[-1]
    past = (app.agent.runs[0]["cwd"] / "往期简报.md").read_text("utf-8")
    assert "昨天的" in past and "太早的" not in past and json.dumps(app.board.cards) == before
    assert "record=r1" in str(n.sections) and "编的" not in str(n.sections) and "周回顾" in n.title


# ---- 命令与登记
def test_config_shows_plain_words_and_upcoming(capsys):
    p = json.dumps({"rhythm": {"briefs": [MORNING, EVENING], "quiet": [{"from": "22:00", "to": "08:00"}]}, "poll_seconds": 300})
    assert cli.main(["config", p]) == 0
    t = capsys.readouterr().out
    assert all(x in t for x in ("简报「收尾」：周一到周五 18:30", "只有：要你亲自处理", "没内容就不发", "每 5 分钟看一次", "22:00 到次日 08:00", "接下来：", "只是预览"))
    assert config.raw() == {}
    cli.main(["config", p, "--apply"])
    assert clock.health()[0]


@pytest.mark.skipif(sys.platform != "darwin", reason="只在 macOS 上跑")
def test_upgrade_replaces_old_registration_only_if_running(monkeypatch, tmp_path):
    import plistlib
    from foreman.osal import macos
    monkeypatch.setattr(macos, "AGENTS", tmp_path)
    o, loaded = osal.current(), [False]
    monkeypatch.setattr(type(o), "schedule_status", lambda s: {"poll": loaded[0], "collect": loaded[0]})
    calls = []
    monkeypatch.setattr(setup, "schedule", lambda: calls.append(1))
    (tmp_path / f"{o.label('collect')}.plist").write_bytes(plistlib.dumps({"ProgramArguments": ["x", "collect"], "StartCalendarInterval": []}))
    assert not setup.refresh_schedule()
    loaded[0] = True
    assert setup.refresh_schedule() and calls == [1]
    for j, a in setup.jobs().items():
        (tmp_path / f"{o.label(j)}.plist").write_bytes(plistlib.dumps({"ProgramArguments": a, "StartInterval": 60}))
    assert not setup.refresh_schedule()


def test_overview_reports_usage(app):
    d = f"{datetime.now():%Y-%m-%d %H:%M}"
    app.board.cards = {"a": {"标题": "审批提醒", "搁置/归档": True, "状态": "建议", "生成日期": d}, "b": {"标题": "写清单", "搁置/归档": False, "状态": "完成", "生成日期": d}}
    o = usage.overview(app)
    assert o["近 30 天的建议"]["搁置"] == ["审批提醒"] and o["近 30 天的建议"]["交给过 agent 或已完成"] == 1 and o["节奏"][0].startswith("简报「每日简报」")


def test_titles_tell_briefs_apart():
    two = {"name": "简报", "at": ["08:30", "18:30"]}
    assert brief.title(two, at("18:30")) == "🌙 简报 01-15 18:30" and brief.title(MORNING, at("08:30")) == "☀️ 早报 01-15"
