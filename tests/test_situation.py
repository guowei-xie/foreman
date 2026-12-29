"""近期情况：到期自动失效；自己说的直接生效，自动发现的你同意才生效。"""
import json
from datetime import date, datetime, timedelta

import pytest
from conftest import DONE, PLAN

from foreman import cli, config
from foreman.core import collect, flow, learn, situation, usage
from test_collect import RESULT, reply, srcs  # noqa: F401
from test_learn import drag, js

NOW, day = datetime.now(), lambda n: f"{date.today() + timedelta(days=n)}"
FOUND = {"内容": "小王休假", "截止": day(5), "依据": "项目群 小王：下周休假"}


def test_said_by_you_works_at_once_and_expires(app):
    x = situation.add(app, "18 号前封版", day(2))
    assert situation.add(app, "先做客户 A")["截止"] == day(3), "没说到哪天按 3 天算"
    assert "18 号前封版" in situation.background() and len(usage.overview(app)["近期情况"]["生效中"]) == 2
    at = lambda n: [i["内容"] for i in situation.active(date.today() + timedelta(days=n))]
    assert len(at(2)) == 2 and at(3) == ["先做客户 A"] and at(4) == [], "截止当天仍有效"
    situation.drop(app, x["id"])
    assert at(0) == ["先做客户 A"]


@pytest.mark.parametrize("text, until", [("x", day(-1)), ("x", day(31)), ("x", "下周"), ("", ""), ("长" * 81, "")])
def test_bad_input_is_refused(app, text, until):
    with pytest.raises(ValueError):
        situation.add(app, text, until)
    assert not situation.active()


def test_yours_are_never_pushed_out(app):
    for i in range(14):
        situation.add(app, f"情况{i}", day(9))
    with situation._edit(app) as d:
        situation._put(d, [{"内容": "发现的", "截止": day(1)}], situation.FOUND)
    situation.add(app, "新的")
    assert "发现的" not in situation.text() and len(situation.active()) == 15
    with pytest.raises(RuntimeError, match="满了"):
        situation.add(app, "再来一条")
    assert len(situation.active()) == 15


def test_reaches_every_stage(app, card, srcs):  # noqa: F811
    situation.add(app, "小王休假")
    app.agent.replies = [[PLAN], [DONE]]
    flow.poll(app)
    card["状态"] = "交给 agent"
    flow.poll(app)
    reply(app)
    collect.once(app, dry=True)
    assert len(app.agent.runs) == 3 and all("小王休假" in r["prompt"] and "{{" not in r["prompt"] for r in app.agent.runs)


def test_found_ones_need_your_consent(app, srcs):  # noqa: F811
    reply(app, {**RESULT, "situation": [FOUND]})
    note = collect.once(app)
    cid = next(iter(situation.load()["proposals"]))
    assert any("近期情况" in h for h, _ in note.sections) and not situation.active()
    assert cid not in [c["id"] for c in learn.others(app.board.read())], "不当成工作"
    n = len(app.agent.runs)
    drag(app, cid)
    assert "小王休假" in situation.text() and app.board.cards[cid]["状态"] == "完成" and len(app.agent.runs) == n, "直接拖不调模型"


def test_feedback_edits_and_undoes(app):
    cid = situation.propose(app, [FOUND, {**FOUND, "内容": "封版"}], NOW)["id"]
    app.agent.replies = [js({"items": [{"内容": "封版", "截止": day(20)}]})]
    drag(app, cid, "只要第 2 条，延长")
    assert situation.text() == f"- 封版（到 {day(20)}）" and "小王休假" in situation.known(app.board.read())["用户不要的"]
    app.agent.replies = [js({"items": [{"内容": "封版", "截止": "周五"}]})]
    drag(app, cid, "改到周五")
    assert app.board.cards[cid]["进度"] == "出错" and "封版" in situation.text(), "改坏了保持原样"
    app.agent.replies = [js({"items": []})]
    drag(app, cid, "全部撤销")
    assert not situation.active()


def test_does_not_pile_up_or_repeat(app):
    cid = situation.propose(app, [FOUND], NOW)["id"]
    other = {**FOUND, "内容": "封版"}
    assert situation.propose(app, [other], NOW) is None, "上一张还没处理"
    app.board.cards[cid]["搁置/归档"] = True
    assert situation.propose(app, [FOUND], NOW) is None, "不要的不再提"
    b = situation.propose(app, [other], NOW)["id"]
    d = situation.load()
    d["proposals"][b]["items"][0]["截止"] = day(-1)
    config.write_json(app.home / "state" / "situation.json", d)
    assert situation.propose(app, [{**FOUND, "内容": "搬家"}], NOW), "都过期了就不再挡着"
    assert app.board.cards[b]["搁置/归档"]


def test_found_ones_are_checked(app):
    rows = [{**FOUND, "截止": day(-1)}, {**FOUND, "依据": ""}, {**FOUND, "内容": "很久", "截止": day(90)}]
    situation.propose(app, rows, NOW)
    items = next(iter(situation.load()["proposals"].values()))["items"]
    assert [(x["内容"], x["截止"]) for x in items] == [("很久", day(14))]
    app.cfg = config.update({"situation": False})
    assert situation.fresh(app, [{**FOUND, "内容": "另一条"}], []) == []


def test_preview_only_lists(app, srcs):  # noqa: F811
    reply(app, {**RESULT, "situation": [FOUND], "skipped": [{"事项": "团建报名", "理由": "已截止"}]})
    collect.once(app, dry=True)
    text = next((app.home / "data").glob("*/简报.md")).read_text("utf-8")
    assert "小王休假" in text and "团建报名：已截止" in text and not app.board.cards and not situation.load()["proposals"]


def test_command_line(monkeypatch, app, capsys):
    monkeypatch.setattr(cli, "_app", lambda: app)
    assert cli.main(["situation", "--add", "封版", "--until", day(1)]) == 0 and cli.main(["situation"]) == 0
    assert json.loads(capsys.readouterr().out.split("\n", 1)[1])[0]["内容"] == "封版"
    assert cli.main(["situation", "--drop", "没有"]) == 2 and cli.main(["situation", "--drop", "s1"]) == 0


def test_kept_preferences_have_a_cap(app):
    item = lambda i: {"id": f"p{i}", "方面": "提建议", "偏好": f"规则{i}", "日期": day(0)}
    with learn._edit(app) as d:
        d.update(items=[item(i) for i in range(20)], next=20)
        d["proposals"]["c"] = {"date": day(0), "items": [{"方面": "提建议", "偏好": "新的", "发现": "", "替换": ""}]}
    app.board.cards["c"] = {"标题": "偏好建议", "状态": "建议"}
    drag(app, "c")
    assert app.board.cards["c"]["进度"] == "出错" and len(learn.load()["items"]) == 20 and "新的" not in learn.rules("提建议")
    learn.drop(app, "p0")
    drag(app, "c")
    assert "新的" in learn.rules("提建议") and len(learn.load()["items"]) == 20
