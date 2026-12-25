"""从选择里学偏好：依据要站得住，你同意才生效。"""
import json
from datetime import datetime, timedelta

import pytest
from conftest import DONE, PLAN

from foreman import config
from foreman.core import collect, flow, learn, usage
from test_collect import RESULT, reply, srcs  # noqa: F401

NOW = datetime.now()
D = f"{NOW:%Y-%m-%d}"


def js(x):
    return ["===JSON===\n" + json.dumps(x, ensure_ascii=False) + "\n===END==="]


@pytest.fixture
def history(app):
    """3 张没采用就搁置，2 张做完。"""
    for i in range(3):
        app.board.cards[f"s{i}"] = {"标题": f"写周报{i}", "状态": "建议", "搁置/归档": True, "生成日期": D}
    for i in range(2):
        app.board.cards[f"d{i}"] = {"标题": f"列清单{i}", "状态": "完成", "进度": "已交付", "搁置/归档": True, "生成日期": D}
    return app.board.cards


ITEM = {"方面": "提建议", "偏好": "周报类的事少提", "发现": "3 条都搁置了", "依据": [{"卡片": f"s{i}"} for i in range(3)]}


def found(items=(ITEM,), reason="不需要"):
    return js({"reasons": {f"s{i}": {"原因": reason, "证据": "x"} for i in range(3)}, "items": list(items)})


def propose(app, *items):
    app.agent.replies = [found(items or (ITEM,))]
    return learn.weekly(app, NOW)["id"]


def drag(app, cid, fb=None):
    app.board.cards[cid].update({"状态": "交给 agent"}, **({"我的反馈": fb} if fb else {}))
    flow.poll(app)


def test_nothing_changes_until_you_agree(app, history):
    cid = propose(app)
    c = history[cid]
    assert c["状态"] == "建议" and "周报类的事少提" in c["任务说明"] and "写周报0" in c["依据"] and not learn.rules("提建议")
    assert not (app.home / "state" / "learn").exists(), "聊天摘录用完就删"
    drag(app, cid)
    assert "周报类的事少提" in learn.rules("提建议") and c["状态"] == "完成"
    assert len(app.agent.runs) == 1, "直接采纳不调模型，也不出 plan"
    assert "偏好已记住" in app.notifier.inner.sent[-1].title


def test_feedback_edits_and_undoes(app, history):
    two = {**ITEM, "偏好": "每份最多 3 条"}
    cid = propose(app, ITEM, two)
    app.agent.replies = [js({"items": [two]})]
    drag(app, cid, "只要第 2 条")
    assert learn.rules("提建议") == "- 每份最多 3 条" and history[cid]["我的反馈"] is None
    assert learn.load()["proposals"][cid]["refused"] == ["周报类的事少提"]
    app.agent.replies = [js({"items": []})]
    drag(app, cid, "全部撤销")
    assert not learn.load()["items"] and "没有保留" in history[cid]["最新进展"]


def test_failed_edit_keeps_everything_and_can_retry(app, history):
    cid = propose(app)
    app.agent.replies = [js({"items": [{"方面": "别的", "偏好": "x"}]})]
    drag(app, cid, "改一下")
    assert history[cid]["进度"] == "出错" and history[cid]["我的反馈"] == "改一下" and not learn.load()["items"]
    app.agent.replies = [js({"items": [ITEM]})]
    drag(app, cid)
    assert learn.rules("提建议")


def test_replacing_a_rule_can_be_undone(app, history):
    a = propose(app)
    drag(app, a)
    with learn._edit(app) as d:
        d.update(last="", seen={})
    b = propose(app, {**ITEM, "偏好": "周报只在周五提", "替换": "p1"})
    assert "会替换现有的：周报类的事少提" in history[b]["任务说明"]
    drag(app, b)
    assert learn.rules("提建议") == "- 周报只在周五提"
    app.agent.replies = [js({"items": []})]
    drag(app, b, "撤销")
    assert learn.rules("提建议") == "- 周报类的事少提"


@pytest.mark.parametrize("item, reason", [
    (ITEM, "拿不准"),
    ({**ITEM, "依据": ITEM["依据"][:2]}, "不需要"),
    ({**ITEM, "依据": [{"卡片": "s0"}] * 3}, "不需要"),
    ({**ITEM, "依据": [{"卡片": f"没有{i}"} for i in range(3)]}, "不需要"),
    ({**ITEM, "依据": [{"日期": D, "事": f"导数{i}"} for i in range(3)]}, "不需要"),      # 都在同一天
    ({**ITEM, "方面": "方案和报告"}, "不需要"),                                           # 没写过反馈
])
def test_weak_evidence_is_not_proposed(app, history, item, reason):
    app.agent.replies = [found([item], reason)]
    assert learn.weekly(app, NOW) is None and len(history) == 5


def test_repeated_manual_work_counts(app, history):
    it = {**ITEM, "偏好": "周一主动提导数", "依据": [{"日期": f"{NOW - timedelta(days=i):%Y-%m-%d}", "事": "导数"} for i in range(3)]}
    assert "你自己做了：导数" in history[propose(app, it)]["依据"]


def test_does_not_run_when_pointless(app, history):
    app.cfg = config.update({"learn": False})
    assert learn.weekly(app, NOW) is None
    app.cfg = config.update({"learn": True})
    gone = history.pop("d1")
    assert learn.weekly(app, NOW) is None, "样本不够"
    history["d1"] = gone
    cid = propose(app)
    assert learn.weekly(app, NOW) is None, "一周一次"
    later = NOW + timedelta(days=7)
    history["d2"] = {**gone}
    assert learn.weekly(app, later) is None, "上一张还没处理"
    history[cid]["搁置/归档"] = True
    del history["d2"]
    assert learn.weekly(app, later) is None, "没有新情况"
    history["d2"] = {**gone}
    app.agent.during = lambda: seen.append(json.loads((app.home / "state/learn/已有偏好.json").read_text("utf-8")))
    seen = []
    app.agent.replies = [found([])]
    assert learn.weekly(app, later) is None and seen[0]["你拒绝过的"] == ["周报类的事少提"]


def test_merged_and_preplanned_cards_are_told_apart(app, history):
    history["m"] = {"标题": "并掉的", "状态": "建议", "搁置/归档": True, "生成日期": D, "下一步": "已并入「x」"}
    app.save("s0", {"session": "a", "preplan": {"依据": ""}})
    app.save("s1", {"session": "b", "feedback_log": [{"text": "太长"}]})
    r = {x["id"]: x for x in learn.records(app, NOW)}
    assert "m" not in r and r["s0"]["结果"] == "没采用就搁置" and r["s0"]["提前备好了方案"]
    assert r["s1"]["结果"] == "交给 agent 后又搁置" and r["s1"]["你写过的反馈"] == ["太长"]


def test_shelving_time_is_recorded_once(app, history):
    flow.poll(app)
    history["x"] = {"标题": "新的", "状态": "建议", "搁置/归档": True, "生成日期": D}
    flow.poll(app)
    at = json.loads((app.home / "state/shelved.json").read_text("utf-8"))
    assert at["s0"] == "" and at["x"].startswith(D), "升级前就搁置的不知道时间"


def test_writing_rules_reach_plan_and_product(app, card):
    with learn._edit(app) as d:
        d["items"] = [{"id": "p1", "方面": "方案和报告", "偏好": "先给表格", "日期": D}, {"id": "p2", "方面": "提建议", "偏好": "少提周报", "日期": D}]
    app.agent.replies = [[PLAN], [DONE]]
    flow.poll(app)
    card["状态"] = "交给 agent"
    flow.poll(app)
    assert all("先给表格" in r["prompt"] and "少提周报" not in r["prompt"] for r in app.agent.runs[:2])
    assert usage.overview(app)["从选择里学偏好"]["已记住"][0]["id"] == "p1"
    learn.drop(app, "p1")
    assert not learn.writing()
    with pytest.raises(ValueError):
        learn.drop(app, "p1")


def test_brief_carries_the_card_and_hides_it_from_the_model(app, srcs, history):  # noqa: F811
    reply(app)
    app.agent.replies.append(found())
    note = collect.once(app)
    assert any("要不要记住" in h for h, _ in note.sections)
    cid = next(iter(learn.load()["proposals"]))
    reply(app)
    collect.once(app)
    day = sorted((app.home / "data").glob("*"))[-1]
    assert cid not in (day / "看板现有卡片.json").read_text("utf-8")
    assert "{{" not in app.agent.runs[-1]["prompt"]


def test_failure_does_not_block_the_brief(app, srcs, history):  # noqa: F811
    reply(app)
    app.agent.replies += [["乱写"], ["还是乱写"]]
    assert collect.once(app).sections and app.notifier.inner.sent
    assert not learn.load()["last"], "下一份简报再试"
