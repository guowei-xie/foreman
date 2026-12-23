"""出建议时预先备好 plan：拖一次直接执行；关掉后和原来一样。"""
import json

import pytest
from conftest import DONE, PLAN

from foreman import config, sources
from foreman.core import brief, collect, flow, ledger, takeover
from foreman.core.app import Stopped
from test_collect import RESULT, Fake


@pytest.fixture
def sug(app):
    app.board.cards["r1"] = {"标题": "写清单", "状态": "建议", "类型": "文档分析", "下一步": "有人等", "依据": "群里说的"}
    return app.board.cards["r1"]


def ready(app):
    app.agent.replies = [[PLAN]]
    return flow.preplan(app, "r1")


def drag(app, fb=None):
    app.board.cards["r1"].update({"状态": "交给 agent"}, **({"我的反馈": fb} if fb else {}))
    flow.poll(app)


def collected(app, monkeypatch, replies, new=RESULT["new"]):
    monkeypatch.setattr(sources, "BUILTIN", [Fake("a")])
    monkeypatch.setattr(ledger, "review", lambda a: {"merged": [], "gone": [], "order": [], "hints": [], "overview": ""})
    app.agent.replies = [["===JSON===\n" + json.dumps({**RESULT, "new": new}, ensure_ascii=False) + "\n===END==="], *replies]
    return collect.once(app)


def test_brief_arrives_with_plans_ready(app, monkeypatch):
    note = collected(app, monkeypatch, [[PLAN]])
    c = next(iter(app.board.cards.values()))
    assert c["状态"] == "建议" and c["进度"] == "审核 plan" and "一句话结论" in c["最新进展"] and "有人等" in c["下一步"]
    assert app.board.uploads == ["plan_v1.md"] and not app.agent.runs[1]["caps"].write_dirs, "预出 plan 只读"
    head, rows = note.sections[0]
    assert "拖了直接执行" in head and "一句话结论" in rows[0] and "1 点待你定" in rows[0]
    assert len(app.notifier.inner.sent) == 1, "只发简报，不逐张通知"


def test_turned_off_is_the_old_flow(app, monkeypatch):
    app.cfg = config.update({"preplan": False})
    note = collected(app, monkeypatch, [])
    c = next(iter(app.board.cards.values()))
    assert len(app.agent.runs) == 1 and not c.get("进度") and not c.get("最新进展") and "📋" not in str(note.sections)
    app.agent.replies = [[PLAN]]
    c["状态"] = "交给 agent"
    flow.poll(app)
    assert c["状态"] == "等我处理" and c["进度"] == "审核 plan"


def test_switch_must_be_boolean():
    with pytest.raises(ValueError, match="preplan"):
        config.update({"preplan": "关"})


def test_dry_run_and_uncontrolled_agent_do_not_preplan(app, monkeypatch):
    app.agent.enforces_caps = False
    collected(app, monkeypatch, [])
    app.agent.enforces_caps = True
    app.agent.replies = [["===JSON===\n" + json.dumps(RESULT, ensure_ascii=False) + "\n===END==="]]
    collect.once(app, dry=True)
    assert len(app.agent.runs) == 2


def test_one_failed_plan_does_not_stop_the_rest(app, monkeypatch):
    note = collected(app, monkeypatch, [["坏的"], ["还是坏的"], [PLAN]], RESULT["new"] * 2)
    a, b = app.board.cards.values()
    assert "没能提前备好" in a["最新进展"] and not a["进度"] and a["下一步"] == "有人等" and b["进度"] == "审核 plan"
    assert len(note.sections[0][1]) == 2
    a["状态"], app.agent.replies = "交给 agent", [[PLAN]]
    flow.poll(app)
    assert a["状态"] == "等我处理", "没备好的卡走原来的流程"


def test_time_budget(app, monkeypatch):
    monkeypatch.setattr(collect, "PREPLAN_SECONDS", 0)
    note = collected(app, monkeypatch, [])
    assert len(app.agent.runs) == 1 and note.sections


def test_plain_drag_executes(app, sug):
    ready(app)
    app.agent.replies = [[DONE]]
    drag(app)
    run = app.agent.runs[1]
    assert run["resume"] == app.agent.runs[0]["session"] and run["caps"].write_dirs and "已批准" in run["prompt"]
    assert "依据有更新" not in run["prompt"] and sug["状态"] == "完成" and "preplan" not in app.state("r1")


def test_feedback_goes_straight_into_execution(app, sug):
    ready(app)
    app.agent.replies = [[DONE]]
    drag(app, fb="只看本周")
    assert "只看本周" in app.agent.runs[1]["prompt"] and app.agent.runs[1]["caps"].write_dirs
    assert sug["状态"] == "完成" and "你的反馈：只看本周" in sug["最新进展"] and sug["我的反馈"] is None


def test_news_after_plan_reaches_execution(app, sug):
    ready(app)
    sug["依据"] = "12-24 新进展：改到周五\n\n群里说的"
    app.agent.replies = [[DONE]]
    drag(app)
    assert "改到周五" in app.agent.runs[1]["prompt"] and "===ASK===" in app.agent.runs[1]["prompt"]


@pytest.mark.parametrize("fb", [None, "按月"])
def test_dragged_before_ready_is_reviewed_first(app, sug, fb):
    def early():
        app.agent.during = None
        sug.update({"状态": "交给 agent"}, **({"我的反馈": fb} if fb else {}))
    app.agent.during = early
    ready(app)
    app.agent.replies = [[PLAN]]
    flow.poll(app)
    assert sug["状态"] == "等我处理" and sug["进度"] == "审核 plan"
    assert all(not r["caps"].write_dirs for r in app.agent.runs), "没看过的 plan 不执行"
    assert len(app.agent.runs) == (2 if fb else 1) and (not fb or fb in app.agent.runs[1]["prompt"])


@pytest.mark.parametrize("broken", ["upload", "update"])
def test_undelivered_plan_is_never_executed(app, sug, broken):
    if broken == "upload":
        app.board.fail_upload = True
    else:
        app.board.fail_when = lambda f: f.get("进度") == "审核 plan"
    assert ready(app) is None and not app.state("r1")
    app.board.fail_upload, app.board.fail_when = False, None
    app.agent.replies = [[PLAN]]
    drag(app)
    assert sug["状态"] == "等我处理" and not app.agent.runs[1]["caps"].write_dirs


def test_stopped_while_planning_falls_back(app, sug, monkeypatch):
    def stop(*a, **k):
        raise Stopped()
    monkeypatch.setattr(app, "ask", stop)
    assert flow.preplan(app, "r1") is None and not app.state("r1") and sug["状态"] == "建议"


def test_untouched_preplan_can_still_merge(app, sug, monkeypatch):
    app.board.cards["r2"] = {"标题": "清单", "状态": "建议"}
    ready(app)
    monkeypatch.setattr(ledger, "_ask", lambda *a: {"merge": [{"保留": "r2", "并入": ["r1"], "理由": "同一件事"}]})
    takeover.take(app, "r1", open_=False)
    takeover.cancel(app, "r1")
    assert sug["状态"] == "建议" and ledger.review(app)["merged"] == [], "接管过的不自动合并"
    st = app.state("r1")
    st["preplan"].pop("taken")
    app.save("r1", st)
    assert ledger.review(app)["gone"] == ["r1"]


def test_brief_levels(app):
    data = {"new": [{"标题": "甲", "说明": "x", "plan": {"一句话": "先查再写", "待你定": 0}}]}
    app.cfg["brief"] = {**app.cfg["brief"], "detail": "简要"}
    assert "📋" in str(brief.build(app, data).sections) and "先查再写" not in str(brief.build(app, data).sections)


@pytest.fixture
def old_user(app):
    config.write_json(app.home / "state" / "collect.json", {"sources": {}})


def test_upgraded_user_is_told_once(app, old_user, monkeypatch):
    app.notifier.inner.ok = False
    first = lambda: collected(app, monkeypatch, [], []).sections[0]
    assert "升级后的变化" in first()[0]
    app.notifier.inner.ok = True
    head, rows = first()
    assert "升级后的变化" in head and "直接执行" in rows[0] and "/foreman:setup" in rows[0], "没发出去不算提醒过"
    assert "升级后的变化" not in str(collected(app, monkeypatch, [], []).sections)


def test_new_or_opted_out_user_is_not_told(app, monkeypatch):
    for _ in range(2):
        assert "升级后的变化" not in str(collected(app, monkeypatch, [], []).sections), "新装的一直不提醒"
    (app.home / "state" / "notices.json").unlink()
    app.cfg = config.update({"preplan": False})
    assert "升级后的变化" not in str(collected(app, monkeypatch, [], []).sections)


def test_preview_does_not_use_up_the_notice(app, old_user, monkeypatch):
    monkeypatch.setattr(sources, "BUILTIN", [Fake("a")])
    app.agent.replies = [["===JSON===\n" + json.dumps(RESULT, ensure_ascii=False) + "\n===END==="]]
    collect.once(app, dry=True)
    assert not (app.home / "state" / "notices.json").exists()


def test_notice_is_sent_even_when_brief_is_empty(app, old_user, monkeypatch):
    monkeypatch.setattr(sources, "BUILTIN", [Fake("a")])
    monkeypatch.setattr(ledger, "review", lambda a: {"merged": [], "gone": [], "order": [], "hints": [], "overview": ""})
    app.agent.replies = [["===JSON===\n" + json.dumps({**RESULT, "new": [], "self": []}, ensure_ascii=False) + "\n===END==="]]
    collect.once(app, entry={"name": "收尾", "at": ["18:30"], "empty": "skip"})
    assert len(app.notifier.inner.sent) == 1
