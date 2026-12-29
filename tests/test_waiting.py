"""在等别人：没说时间的过几个工作日提一次，说了时间的过了那天再提。"""
from datetime import date, datetime, timedelta

import pytest

from foreman import config
from foreman.core import brief, collect, waiting
from foreman.sources.base import Ctx
from foreman.sources.feishu_chat import FeishuChat
from test_collect import RESULT, reply, srcs  # noqa: F401

MON = datetime(2026, 1, 12, 17, 0)      # 周一
at = lambda n: (MON + timedelta(days=n)).replace(hour=8, minute=30)
ASK = {"事项": "测试环境地址", "对方": "小赵", "原消息id": "om_1", "到期": ""}


@pytest.fixture
def chat(monkeypatch):
    s = {"sender": "me", "reacted": False}
    monkeypatch.setattr(FeishuChat, "find", lambda self, ctx, mid: {"message_id": mid, "create_time": f"{MON:%Y-%m-%d %H:%M}", "sender": {"id": s["sender"]}, "message_app_link": "L", "content": "测试环境地址发我下？"})
    monkeypatch.setattr(FeishuChat, "reacted", lambda self, ctx, ask: s["reacted"])
    return s


def run(app, n, **res):
    st, late = waiting.refresh(app, res, at(n), {"me": "me"})
    waiting.save(app, st)
    waiting.reminded(app, late, at(n))
    return [x["说明"] for x in late]


def test_workdays_skip_weekends():
    assert waiting.workdays_after(date(2026, 1, 15), 2) == date(2026, 1, 19)


def test_reminds_once_after_two_workdays(app, chat):
    assert run(app, 1, waiting=[ASK]) == [] and waiting.listing(app)[0]["对方"] == "小赵"
    assert waiting.listing(app)[0]["原话"] == "测试环境地址发我下？", "提炼要对照原话判断有没有答复"
    assert run(app, 2) == ["小赵：01-12 问的，还没看到答复"]
    assert run(app, 3, waiting=[ASK]) == [], "只提一次，重复找到也不再提"


def test_reacted_or_not_yours_is_dropped(app, chat):
    chat["sender"] = "ou_a"
    run(app, 1, waiting=[ASK])
    assert not waiting.load(app), "不是你发的不算你在等"
    chat.update(sender="me", reacted=True)
    run(app, 1, waiting=[ASK])
    assert run(app, 2) == [] and not waiting.listing(app)


def test_promised_date_is_respected(app, chat):
    run(app, 1, waiting=[{**ASK, "到期": "2026-01-16"}])
    chat["reacted"] = True                             # 说了时间的，回个表情不算给了
    assert run(app, 3) == [] and run(app, 4) == [], "到期当天还不提"
    assert run(app, 5) == ["小赵：说好 01-16 前，还没看到结果"]
    assert run(app, 6, waiting_update=[{"id": "om_1", "已回": False, "到期": "2026-01-20"}]) == [] and run(app, 8) == []
    assert len(run(app, 9)) == 1, "改了时间，到新的那天再提一次"


def test_date_given_later_and_delivery(app, chat):
    run(app, 1, waiting=[ASK])
    assert run(app, 2, waiting_update=[{"id": "om_1", "已回": False, "到期": "2026-01-15"}]) == []
    assert waiting.listing(app)[0]["到期"] == "2026-01-15"
    assert run(app, 4, waiting_update=[{"id": "om_1", "已回": True}]) == [] and not waiting.listing(app)


def test_can_be_turned_off(app, chat):
    app.cfg = config.update({"waiting_days": 0})
    assert run(app, 5, waiting=[ASK]) == [] and not waiting.load(app)
    with pytest.raises(ValueError):
        config.update({"waiting_days": -1})


def test_counts_only_when_delivered_and_shown(app, srcs, monkeypatch):  # noqa: F811
    old = f"{datetime.now() - timedelta(days=7):%Y-%m-%d %H:%M}"
    monkeypatch.setattr(FeishuChat, "find", lambda self, ctx, mid: {"message_id": mid, "create_time": old, "sender": {"id": "me"}})
    monkeypatch.setattr(FeishuChat, "reacted", lambda self, ctx, ask: False)
    monkeypatch.setattr(Ctx, "me", lambda self: "me")
    reply(app, {**RESULT, "waiting": [ASK]}, n=5)
    has = lambda n: "测试环境地址" in str(n.sections)
    assert has(collect.once(app, dry=True)) and not waiting.load(app), "预览不留状态"
    assert not has(collect.once(app, entry={"name": "收尾", "at": ["18:30"], "sections": ["self"]})), "没展示的不算提醒过"
    app.notifier.inner.ok = False
    assert has(collect.once(app))
    app.notifier.inner.ok = True
    assert has(collect.once(app)) and not has(collect.once(app))


def test_only_reply_content_or_reaction_ends_it(app, monkeypatch, tmp_path):
    ctx = Ctx(MON, at(3), tmp_path, app.cfg, {}, app.agent, {"me": "me"})
    monkeypatch.setattr(Ctx, "need", lambda self, *a: pytest.fail("对方说没说过话不再由程序查"))
    ok = lambda who, **k: FeishuChat().reacted(ctx, {"message_id": "om_1", "reactions": {"details": [{"operator": {"operator_id": i}} for i in who]}, **k})
    assert not ok([]) and not ok(["me"]) and ok(["ou_a"])
    at_b = {"mentions": [{"id": "ou_b"}]}
    assert not ok(["ou_a"], **at_b) and ok(["ou_b"], **at_b), "@了人就只认那个人"


def test_reply_points_follow_notice_setting(app):
    s = lambda: str(brief.build(app, brief.SAMPLE).sections)
    assert "参考要点" in s()
    app.cfg = config.update({"notify": {"product": "结论"}})
    assert "参考要点" not in s()
