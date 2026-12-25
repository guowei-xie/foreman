import pytest
from conftest import DONE, PLAN

from foreman import config
from foreman.core import flow, ledger


def drag(app, fb=None, cid="r1"):
    app.board.cards[cid].update({"状态": "交给 agent"}, **({"我的反馈": fb} if fb else {}))
    flow.poll(app)


def test_late_chatter_does_not_hide_result(app, card):
    app.agent.replies = [["先查一下", PLAN, "后台任务超时了，不影响结果。", "没有别的要补充。"]]
    flow.poll(app)
    assert (app.project / "r1" / "plan_v1.md").read_text("utf-8") == "# 计划\n步骤"
    assert card["进度"] == "审核 plan" and "一句话结论" in card["最新进展"]
    assert "要不要去重" in app.notifier.inner.sent[0].focus


def test_incomplete_output_asks_once_then_fails(app, card):
    app.agent.replies = [["===PLAN===\n只有半截"], ["还是不对"]]
    flow.poll(app)
    assert len(app.agent.runs) == 2 and app.agent.runs[1]["resume"] == app.agent.runs[0]["session"]
    assert card["进度"] == "出错" and not app.board.uploads
    assert list((app.project / "r1").glob("原始输出_plan_*.txt"))


def test_incomplete_output_recovers(app, card):
    app.agent.replies = [["忘了格式"], [PLAN]]
    flow.poll(app)
    assert card["进度"] == "审核 plan"


@pytest.mark.parametrize("broken", ["upload", "update"])
def test_undelivered_plan_cannot_be_approved(app, card, broken):
    app.agent.replies = [[PLAN]]
    if broken == "upload":
        app.board.fail_upload = True
    else:
        app.board.fail_when = lambda f: f.get("进度") == "审核 plan"
    flow.poll(app)
    assert app.state("r1")["phase"] == "error" and "没送到看板" in card["最新进展"]
    app.board.fail_upload, app.board.fail_when = False, None
    drag(app, fb="改成按月")
    assert len(app.agent.runs) == 1, "拖回只能重新发送，不能执行"
    assert app.state("r1")["phase"] == "plan_review" and card["进度"] == "审核 plan"
    assert card["我的反馈"] == "改成按月", "反馈留到下次拖才生效"
    assert app.board.uploads == ["plan_v1.md"], "不重复上传"
    app.agent.replies = [[PLAN]]
    drag(app)
    assert "改成按月" in app.agent.runs[1]["prompt"] and card["我的反馈"] is None


def test_full_cycle_with_non_claude_agent(app, card):
    app.agent.replies = [[PLAN], [PLAN], ["===ASK===\n**卡在哪**：x\n**问题**：选哪个\n**推荐**：A"], [DONE, "收尾"], [DONE]]
    flow.poll(app)
    drag(app, fb="加一步")
    assert "plan 第2版" in card["最新进展"] and "你的反馈：加一步" in card["最新进展"]
    assert not app.agent.runs[1]["caps"].write_dirs, "出 plan 和改 plan 都是只读"
    drag(app)
    assert card["进度"] == "回答问题" and app.agent.runs[2]["caps"].write_dirs == [app.project / "r1"]
    (app.project / "r1" / "产物.html").write_text("x")
    drag(app, fb="B")
    assert card["状态"] == "完成" and "做完了" in card["最新进展"] and "===" not in card["最新进展"]
    assert app.board.uploads == ["plan_v1.md", "plan_v2.md", "产物.html"]
    assert ledger.load()["cards"]["r1"]["事实"][0]["内容"].startswith("口径是父订单号")
    drag(app)
    assert card["状态"] == "完成" and len(app.agent.runs) == 4, "完成后没写反馈就拖：退回，不返工"
    drag(app, fb="换个标题")
    assert "换个标题" in app.agent.runs[4]["prompt"]


def test_urgent_card_goes_first_and_new_arrivals_are_reconsidered(app):
    for i, p in (("a", "P2"), ("b", None), ("c", "P0")):
        app.board.cards[i] = {"标题": i, "状态": "交给 agent", "优先级": p}
    app.agent.replies = [[PLAN]] * 4

    def late():
        app.board.cards.setdefault("d", {"标题": "d", "状态": "交给 agent", "优先级": "P1"})
    app.agent.during = late
    flow.poll(app)
    assert [r["prompt"].split("\n")[0] for r in app.agent.runs] == ["【任务】c", "【任务】d", "【任务】a", "【任务】b"]


def test_interrupted_run_is_reported_not_repeated(app, card):
    card["进度"] = "执行中"
    app.save("r1", {"session": "s", "phase": "plan_review", "attempt": {"kind": "exec", "prompt": "干活"}})
    flow.poll(app)
    assert not app.agent.runs and card["进度"] == "出错" and "中断" in card["最新进展"]
    app.agent.replies = [[DONE]]
    drag(app)
    assert "从中断处继续" in app.agent.runs[0]["prompt"] and card["状态"] == "完成"


def test_agent_that_cannot_enforce_caps_only_plans(app, card):
    app.agent.enforces_caps = False
    app.agent.replies = [[PLAN]]
    flow.poll(app)
    drag(app)
    assert len(app.agent.runs) == 1 and card["进度"] == "出错" and "只允许出 plan" in card["最新进展"]


def test_code_card_needs_registered_repo(app, card):
    card["类型"] = "代码"
    app.agent.replies = [[PLAN]]
    flow.poll(app)
    drag(app)
    assert card["进度"] == "出错" and "登记代码仓库" in card["最新进展"]


def test_archive_after_days(app):
    app.board.cards = {"r1": {"标题": "旧", "状态": "完成", "完成时间": "2020-01-01 00:00"}, "r2": {"标题": "新", "状态": "完成"}}
    flow.poll(app)
    assert app.board.cards["r1"]["搁置/归档"] is True and app.board.cards["r2"]["完成时间"]


def test_review_keeps_delivery_written_meanwhile(app, monkeypatch):
    app.board.cards = {"r1": {"标题": "甲", "状态": "交给 agent"}, "r2": {"标题": "乙", "状态": "建议"}, "r3": {"标题": "丙", "状态": "建议"}}

    def ask(a, cards, states, d):   # 模型判断期间：r1 交付；r3 被 agent 接手
        ledger.note(app, next(c for c in cards if c["id"] == "r1"), "新结论", ["新事实"])
        app.save("r3", {"session": "x"})
        return {"cards": {"r1": {"项目": "P", "目标": "g", "依赖": [], "重复": []}, "r2": {"项目": "P", "依赖": ["r1"]}},
                "facts": {"r1": ["盘点补的"], "r2": ["乙的事实"]}, "order": ["r3", "r2"],
                "merge": [{"保留": "r2", "并入": ["r3"], "理由": "同一件事"}]}

    monkeypatch.setattr(ledger, "_ask", ask)
    r = ledger.review(app)
    e = ledger.load()["cards"]
    assert e["r1"]["结论"] == "新结论" and [f["内容"] for f in e["r1"]["事实"]] == ["新事实"]
    assert e["r1"]["项目"] == "P" and e["r1"]["下游"] == ["r2"] and e["r2"]["事实"][0]["内容"] == "乙的事实"
    assert r["merged"] == [] and not app.board.cards["r3"].get("搁置/归档")
    assert "上游" in ledger.context("r2") and "新事实" in ledger.context("r2")
