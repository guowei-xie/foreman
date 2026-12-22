import threading
import time

import pytest
from conftest import DONE, PLAN

from foreman.core import flow, takeover


@pytest.fixture
def planned(app, card):
    app.agent.replies = [[PLAN]]
    flow.poll(app)
    app.agent.runs.clear()
    return card


def test_takeover_pauses_background(app, planned):
    r = takeover.take(app, "r1")
    sid = app.state("r1")["session"]
    assert r["已打开"] and app.agent.launched == [(sid, "terminal")] and planned["进度"] == "人工接管中"
    planned["状态"] = "交给 agent"
    flow.poll(app)
    assert not app.agent.runs and planned["状态"] == "等我处理", "接管期间拖卡不执行"
    row = takeover.listing(app)[0]
    assert row["接管中"] and row["会话"] == sid


@pytest.mark.parametrize("mode,kind,writes", [("done", "已由用户完成", True), ("continue", "继续执行到交付", True), ("replan", "重新出一版 plan", False)])
def test_handback_continues_from_a_fork(app, planned, mode, kind, writes):
    takeover.take(app, "r1")
    sid = app.state("r1")["session"]
    app.agent.opened = {sid: "终端"}                  # 窗口没关也能交还
    app.agent.replies = [[PLAN] if mode == "replan" else [DONE]]
    takeover.give_back(app, "r1", mode, "表头用中文")
    flow.poll(app)
    run = app.agent.runs[0]
    assert run["resume"] == sid and run["session"] != sid, "从原会话分出新会话"
    assert "表头用中文" in run["prompt"] and bool(run["caps"].write_dirs) == writes
    assert kind.replace("已由用户完成", "已经由用户完成") in run["prompt"]
    assert planned["状态"] == ("等我处理" if mode == "replan" else "完成")
    st = app.state("r1")
    assert st["session"] == run["session"] and "takeover" not in st and "handback" not in st


def test_opening_session_directly_counts_as_takeover(app, planned):
    app.agent.opened = {app.state("r1")["session"]: "桌面端"}
    flow.poll(app)
    assert planned["进度"] == "人工接管中" and "桌面端" in planned["下一步"]
    app.agent.opened = {}
    flow.poll(app)
    assert planned["进度"] == "审核 plan" and "takeover" not in app.state("r1"), "关掉会话自动恢复"
    app.agent.opened = {app.state("r1")["session"]: "终端"}
    planned["状态"] = "交给 agent"
    flow.poll(app)
    assert not app.agent.runs and app.notifier.inner.sent[-1].title.startswith("⏸")


def test_explicit_takeover_survives_closing_the_window(app, planned):
    takeover.take(app, "r1")
    flow.poll(app)
    assert planned["进度"] == "人工接管中"


def test_reminds_once_after_a_day(app, planned):
    takeover.take(app, "r1")
    st = app.state("r1")
    st["takeover"]["at"] = time.time() - 25 * 3600
    app.save("r1", st)
    n = len(app.notifier.inner.sent)
    flow.poll(app)
    flow.poll(app)
    assert len(app.notifier.inner.sent) == n + 1


def test_running_card_must_be_stopped_first(app, planned):
    planned["状态"] = "交给 agent"
    began, killed = threading.Event(), threading.Event()
    app.os.kill_tree = lambda pid: killed.set()

    def busy():
        began.set()
        assert killed.wait(10)
        raise RuntimeError("进程被停止")
    app.agent.during = busy
    t = threading.Thread(target=flow.poll, args=(app,))
    t.start()
    assert began.wait(10)
    with pytest.raises(takeover.Refused, match="--stop"):
        takeover.take(app, "r1")
    takeover.take(app, "r1", stop=True)
    t.join(10)
    assert planned["进度"] == "人工接管中" and app.state("r1")["takeover"]["auto"] is False
    app.agent.during, app.agent.replies = None, [[DONE]]
    takeover.give_back(app, "r1", "continue")
    flow.poll(app)
    assert planned["状态"] == "完成"


def test_stopping_after_result_arrived_keeps_takeover(app, planned):
    """停止信号到达时会话刚好跑完：也算接管，不再往下发布。"""
    planned["状态"] = "交给 agent"
    app.agent.replies = [[DONE]]

    def flag():
        app.stop_file("r1").parent.mkdir(parents=True, exist_ok=True)
        app.stop_file("r1").touch()
    app.agent.during = flag
    flow.poll(app)
    assert planned["进度"] == "人工接管中"


def test_error_during_forked_handback_retries_from_original(app, planned):
    takeover.take(app, "r1")
    sid = app.state("r1")["session"]
    takeover.give_back(app, "r1", "continue")
    app.agent.during = lambda: (_ for _ in ()).throw(RuntimeError("断网"))
    flow.poll(app)
    assert planned["进度"] == "出错"
    app.agent.during, app.agent.replies = None, [[DONE]]
    planned["状态"] = "交给 agent"
    flow.poll(app)
    assert app.agent.runs[-1]["resume"] == sid and app.agent.runs[-1]["session"] != sid and planned["状态"] == "完成"


def test_refusals(app, card):
    with pytest.raises(takeover.Refused, match="还没有会话"):
        takeover.take(app, "r1")
    with pytest.raises(takeover.Refused, match="不在人工接管中"):
        takeover.give_back(app, "r1", "done")


def test_listing_points_at_latest_plan_and_product(app, planned, monkeypatch):
    d = app.work("r1", app.state("r1"))
    d.mkdir(parents=True, exist_ok=True)
    for n in (2, 10):
        (d / f"plan_v{n}.md").write_text("x", "utf-8")
    row = takeover.listing(app)[0]
    assert row["plan"].endswith("plan_v10.md") and row["产物"] == ""
    with pytest.raises(takeover.Refused):
        takeover.show(app, "r1", "product")
    (d / "产物.html").write_text("x", "utf-8")
    urls = []
    monkeypatch.setattr(app.os, "open_url", lambda u: urls.append(u) or True)
    assert takeover.listing(app)[0]["产物"].endswith("产物.html")
    assert takeover.show(app, "r1", "product")["已打开"] and urls[0].startswith("file://")


def test_cancel_restores_without_running(app, planned):
    before = {k: planned[k] for k in ("状态", "进度", "下一步")}
    takeover.take(app, "r1")
    sid = app.state("r1")["session"]
    app.agent.opened = {sid: "终端"}
    with pytest.raises(takeover.Refused, match="先关掉会话"):
        takeover.cancel(app, "r1")
    app.agent.opened = {}
    takeover.cancel(app, "r1")
    assert {k: planned[k] for k in before} == before and "takeover" not in app.state("r1")
    flow.poll(app)
    assert not app.agent.runs
    with pytest.raises(takeover.Refused):
        takeover.cancel(app, "r1")
