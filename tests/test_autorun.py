"""直接执行：新建议不用拖，做完和简报合成一条；没打开时一切照旧。"""
import re
import threading
from datetime import datetime

import pytest
from conftest import DONE, PLAN

from foreman import config, rhythm
from foreman.agents.base import Reply
from foreman.core import autorun, brief, collect, flow, learn, ledger, takeover
from foreman.core.app import Stopped
from test_collect import RESULT
from test_preplan import collected, drag, sug  # noqa: F401

ASK = "===ASK===\n**卡在哪**：缺口径\n**问题**：按哪个口径算？\n**推荐**：A，和上月一致"
NEW = RESULT["new"][0]
three = [{**NEW, "标题": t} for t in ("甲", "乙", "丙")]


@pytest.fixture
def on(app, monkeypatch):
    monkeypatch.setattr(autorun, "WORKERS", 1)         # 按顺序做，回复才对得上
    app.cfg = config.update({"brief": {"auto": True}})
    return app


def cards(app):
    return {c["标题"]: c for c in app.board.cards.values()}


def test_result_comes_with_the_brief(on, monkeypatch):
    note = collected(on, monkeypatch, [[PLAN], [DONE]])
    c = next(iter(on.board.cards.values()))
    assert c["状态"] == "完成" and "已交付" in c["最新进展"] and on.board.uploads == ["plan_v1.md"]
    head, rows = note.sections[0]
    assert "已直接执行 1 条" in head and rows[0].startswith("✅") and "做完了" in rows[0]
    assert len(on.notifier.inner.sent) == 1, "只有简报这一条"
    plan, run = on.agent.runs[1:]
    assert not plan["caps"].write_dirs and run["resume"] and "没有经过审核" in run["prompt"] and "默认选择" in run["prompt"]


def test_off_by_default_and_must_be_boolean(app, monkeypatch):
    collected(app, monkeypatch, [[PLAN]])
    assert next(iter(app.board.cards.values()))["状态"] == "建议"
    with pytest.raises(ValueError, match="auto"):
        config.update({"brief": {"auto": "开"}})


def test_same_permissions_as_dragging(on, monkeypatch):
    collected(on, monkeypatch, [[PLAN], [DONE]])
    auto = on.agent.runs[-1]["caps"]
    on.cfg = config.update({"brief": {"auto": False}})
    collected(on, monkeypatch, [[PLAN], [DONE]], [{**NEW, "标题": "另一件"}])
    cid = next(k for k, c in on.board.cards.items() if c["标题"] == "另一件")
    on.board.cards[cid]["状态"] = "交给 agent"
    flow.poll(on)
    mine = on.agent.runs[-1]["caps"]
    assert (auto.commands, auto.deny, len(auto.write_dirs)) == (mine.commands, mine.deny, len(mine.write_dirs))


def test_question_and_error_do_not_stop_the_rest(on, monkeypatch):
    note = collected(on, monkeypatch, [[PLAN], [ASK], ["坏"], ["还是坏"], [PLAN], [DONE]], three)
    rows = note.sections[0][1]
    assert rows[0].startswith("❓") and "按哪个口径" in rows[0] and "和上月一致" in rows[0]
    assert rows[1].startswith("❌") and rows[2].startswith("✅")
    c = cards(on)
    assert (c["甲"]["状态"], c["甲"]["进度"]) == ("等我处理", "回答问题") and c["乙"]["进度"] == "出错" and c["丙"]["状态"] == "完成"
    assert len(on.notifier.inner.sent) == 1


def test_retry_after_error_still_runs_through(on, monkeypatch):
    collected(on, monkeypatch, [["坏"], ["还是坏"]])
    c = next(iter(on.board.cards.values()))
    on.agent.replies, c["状态"] = [[PLAN], [DONE]], "交给 agent"
    flow.poll(on)
    assert c["状态"] == "完成" and on.notifier.inner.sent[-1].title == "✅ 已交付"


def test_code_and_duplicates_wait_for_you(on, monkeypatch, tmp_path):
    repo = {"name": "r", "path": str(tmp_path / "r"), "base": "main"}
    on.cfg = config.update({"repos": [repo]})
    monkeypatch.setattr(ledger, "load", lambda: {"cards": {"n1": {"重复": ["n2"]}, "n2": {"重复": ["n1"]}}})
    monkeypatch.setattr(ledger, "context", lambda cid: "")
    note = collected(on, monkeypatch, [[PLAN]] * 3, [{**three[0], "类型": "代码"}, *three[1:]])
    assert {c["状态"] for c in on.board.cards.values()} == {"建议"} and "新建议 3 条" in note.sections[0][0] and "📋" in note.sections[0][1][0]


def test_upstream_goes_first(on, monkeypatch):
    monkeypatch.setattr(ledger, "load", lambda: {"cards": {"n0": {"依赖": ["n2"]}}})
    monkeypatch.setattr(ledger, "context", lambda cid: "")
    collected(on, monkeypatch, [[PLAN], [DONE]] * 3, three)
    assert [m[1] for r in on.agent.runs if (m := re.search("【任务】(.)", r["prompt"]))] == ["乙", "丙", "甲"]


def test_slow_one_is_reported_later(on, monkeypatch):
    monkeypatch.setattr(autorun, "WAIT", 0.3)
    gate, sent = threading.Event(), on.notifier.inner.sent
    real = on.agent.run

    def slow(prompt, *a, **k):
        if "没有经过审核" in prompt:
            gate.wait(10)
        return real(prompt, *a, **k)
    monkeypatch.setattr(on.agent, "run", slow)
    send = on.notifier.inner.send
    monkeypatch.setattr(on.notifier.inner, "send", lambda n: (send(n), gate.set())[0])
    note = collected(on, monkeypatch, [[PLAN], [DONE]])
    assert "还在做" in note.sections[0][1][0] and [n.title[:1] for n in sent][1:] == ["✅"], "先简报，做完单独通知"


def test_results_are_not_lost_when_brief_fails(on, monkeypatch):
    monkeypatch.setattr(collect.brief, "build", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        collected(on, monkeypatch, [[PLAN], [DONE]])
    assert [n.title for n in on.notifier.inner.sent] == ["✅ 已交付"]


def test_preview_and_briefs_without_new_do_nothing(on, monkeypatch):
    on.agent.enforces_caps = True
    monkeypatch.setattr(collect, "gather", lambda *a, **k: {"got": {}, "failed": {}, "start": datetime.now(), "shared": {}})
    monkeypatch.setattr(collect, "distill", lambda *a, **k: {"new": [NEW]})
    note = collect.once(on, dry=True)
    assert "正式出简报时会直接执行" in note.sections[0][0] and not on.agent.runs
    on.cfg = config.update({"preplan": False, "learn": False})
    monkeypatch.setattr(ledger, "review", lambda a: {"merged": [], "gone": [], "order": [], "hints": [], "overview": ""})
    collect.once(on, entry={"name": "收尾", "at": ["18:30"], "sections": ["self"]})
    assert not on.agent.runs and next(iter(on.board.cards.values()))["状态"] == "建议"


def test_only_untouched_suggestions(on, sug):  # noqa: F811
    sug["我的反馈"] = "先别做"
    assert not flow.auto(on, "r1")
    sug.update({"我的反馈": None, "状态": "等我处理"})
    assert not flow.auto(on, "r1") and not on.agent.runs


def test_ready_plan_is_executed_and_basis_change_is_told(on, sug):  # noqa: F811
    on.agent.replies = [[PLAN], [DONE]]
    flow.preplan(on, "r1")
    sug["依据"] = "群里说的，又改了"
    assert flow.auto(on, "r1") and sug["状态"] == "完成" and "又改了" in on.agent.runs[-1]["prompt"] and len(on.agent.runs) == 2


def test_stopped_halfway_becomes_takeover(on, sug):  # noqa: F811
    on.agent.replies = [[PLAN]]
    on.agent.during = lambda: (_ for _ in ()).throw(Stopped())
    assert flow.auto(on, "r1") and on.state("r1")["takeover"] and sug["进度"] == "人工接管中"
    on.agent.during = None
    takeover.give_back(on, "r1", "replan")
    flow.poll(on)
    assert sug["进度"] == "审核 plan", "你接手过的，重新出的 plan 要给你看"


def test_not_counted_as_your_choice(on, sug):  # noqa: F811
    on.agent.replies = [[PLAN], [DONE], [DONE]]
    flow.auto(on, "r1")
    c = {**sug, "搁置/归档": False}
    assert learn.outcome(c, on.state("r1")) == ""
    drag(on, "短一点")
    assert learn.outcome({**sug, "搁置/归档": False}, on.state("r1")) == "交给 agent 做完"


def test_two_at_a_time(app, monkeypatch):
    app.cfg = config.update({"brief": {"auto": True}})
    meet = threading.Barrier(2, timeout=10)
    real = app.agent.run

    def run(prompt, caps, cwd, *, session, **k):
        if "【任务】" in prompt:
            meet.wait()                               # 两件没有同时在做就会超时
            return Reply([PLAN], session)
        return Reply([DONE], session) if "没有经过审核" in prompt else real(prompt, caps, cwd, session=session, **k)
    monkeypatch.setattr(app.agent, "run", run)
    collected(app, monkeypatch, [], three[:2])
    assert {c["状态"] for c in app.board.cards.values()} == {"完成"}
    assert len(ledger.load()["cards"]) == 2, "同时交付，台账都记上"


def test_can_be_set_for_one_brief():
    cfg = config.update({"rhythm": {"briefs": [{"name": "早报", "at": ["08:30"], "auto": True}, {"name": "收尾", "at": ["18:30"]}]}})
    a, b = rhythm.describe(cfg)[:2]
    assert "直接执行" in a and "直接执行" not in b


def test_todos_read_as_one_line(app):
    x = {"id": "r1", "标题": "甲", "优先级": "P0", "run": {"kind": "done", "结论": "好了", "要点": "**❗ 要你做**\n- 核对数字。\n- 发给小王。", "链接": "L"}}
    row = brief.build(app, {"new": [x]}).sections[0][1][0]
    assert "[打开报告](L)" in row and row.endswith("**❗ 要你做**：核对数字；发给小王")
