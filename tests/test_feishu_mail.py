"""飞书邮箱：只读、按话题合并、跳过验证码；用到邮件的新建议不直接执行。"""
import json
import time
from datetime import datetime, timedelta

import pytest
from conftest import DONE, PLAN

from foreman import config, lark, sources
from foreman.core import autorun, brief, collect, ledger
from foreman.core.perms import DENY, exec_caps, plan_caps
from foreman.sources.base import Ctx
from foreman.sources.feishu_mail import FeishuMail, own_words
from test_collect import RESULT, Fake

NOW, ME = datetime(2026, 1, 15, 8, 30), "me@example.com"


def mail(i, date, who="li@example.com", subject="合同", thread="t1", body="请今天确认", to=(ME,), cc=(), **k):
    return {"message_id": i, "date": date, "date_formatted": date, "subject": subject, "thread_id": thread, "body_plain_text": body,
            "internal_date": str(int(datetime.strptime(date, "%Y-%m-%d %H:%M").timestamp() * 1000)), "head_from": {"mail_address": who, "name": who.split("@")[0]},
            "to": [{"mail_address": x} for x in to], "cc": [{"mail_address": x} for x in cc], "attachments": [], **k}


@pytest.fixture
def box(app, monkeypatch, tmp_path):
    inbox, sent, calls = [], [], []

    def call(args, **k):
        calls.append(args)
        get = lambda f: args[args.index(f) + 1]
        if "profile" in args:
            return {"ok": True, "data": {"primary_email_address": "Me@example.com"}}
        if "+triage" in args:                          # 真实接口成功时不带 ok
            ms = sorted(inbox if get("--folder-id") == "INBOX" else sent, key=lambda m: m["date"], reverse=True)
            return {"messages": [{x: m[x] for x in ("message_id", "date", "subject", "thread_id")} for m in ms[:int(get("--max"))]], "has_more": len(ms) > int(get("--max"))}
        ids = get("--message-ids").split(",")
        ms = [{**m, **({} if "--html=true" in args else {"body_html": None})} for m in inbox + sent if m["message_id"] in ids]
        return {"ok": True, "data": {"messages": ms}} if ms else {"ok": False, "error": {"code": 1230006, "message": "message not found"}}
    monkeypatch.setattr(lark, "call", call)
    ctx = Ctx(NOW - timedelta(hours=14), NOW, tmp_path, app.cfg, {}, app.agent, {}, time.monotonic() + 60)

    def read():
        n = FeishuMail().collect(ctx)
        return n, (tmp_path / "邮件.md").read_text("utf-8")
    return type("Box", (), {"inbox": inbox, "sent": sent, "calls": calls, "ctx": ctx, "read": staticmethod(read)})


def test_threads_and_how_it_reached_you(box):
    box.inbox += [mail("a", "2026-01-14 20:00", body="背景 发件人：小赵 时间：昨天 旧内容甲"), mail("b", "2026-01-15 08:00", "zhao@example.com", to=("li@example.com",), cc=(ME,), body='同意 发件人： "li"<li@example.com> 时间： 2026年 旧内容乙'),
                  mail("c", "2026-01-15 08:10", "x@example.org", "报价", "t2", to=("all@example.com",), attachments=[{"filename": "报价.xlsx"}, {"filename": "logo.png", "is_inline": True}]),
                  mail("old", "2026-01-13 08:00", subject="早就看过")]
    box.sent += [mail("s", "2026-01-15 08:05", ME, body="好的")]
    n, text = box.read()
    assert n == "3 封" and text.count("\n## ") == 2 and "早就看过" not in text
    assert "旧内容甲" in text and "旧内容乙" not in text, "最早一封保留来龙去脉，后面的去掉引用"
    assert "a，直接发给你）" in text and "b，抄送你）" in text and "c，经邮件组，外部）" in text and "你（邮件，s）：好的" in text
    assert "报价.xlsx" in text and "logo.png" not in text


def test_codes_are_never_written(box):
    box.inbox += [mail("a", "2026-01-15 08:00", subject="你的登录验证码：135790"), mail("b", "2026-01-15 08:01", subject="登录提醒", body="您的验证码是 246801，5 分钟内有效"), mail("c", "2026-01-15 08:02", thread="t3")]
    n, text = box.read()
    assert n == "1 封（跳过 2 封验证码）" and "135790" not in text and "246801" not in text
    assert not any("a" in c[c.index("--message-ids") + 1].split(",") for c in box.calls if "+messages" in c), "标题就能认出的不读正文"


def test_html_only_forward_and_empty(box):
    box.inbox += [mail("a", "2026-01-15 08:00", body="", body_html="<style>p{}</style><p>周五前&nbsp;交表</p>"), mail("z", "2026-01-15 07:00", thread="t2"),
                  mail("b", "2026-01-15 08:01", subject="转发：排期", thread="t2", body="你看下 发件人：小赵 时间：昨天 原文在这"), mail("c", "2026-01-15 08:02", thread="t3", body="")]
    _, text = box.read()
    assert "周五前 交表" in text and "p{}" not in text and "原文在这" in text and "没有文字" in text


@pytest.mark.parametrize("body,mine", [("OK 在 2026年1月2日，20:21，小李 <a@example.com> 写道： 旧", "OK"), ("Sure On Jan 2, 2026, at 8:21, Li <a@example.com> wrote: old", "Sure"),
                                       ('行 From: "Li" Sent: Monday old', "行"), ("发件人：小李 时间：昨天 全是引用", "发件人：小李 时间：昨天 全是引用"), ("在 2026年要写道歉信", "在 2026年要写道歉信")])
def test_quotes(body, mine):
    assert own_words(body) == mine


def test_long_list_reads_further_and_failure_is_reported(box, monkeypatch):
    box.inbox += [mail(f"m{i}", "2026-01-15 08:00", thread=f"t{i}") for i in range(150)]
    assert box.read()[0] == "150 封"
    monkeypatch.setattr(lark, "call", lambda a, **k: {"ok": False, "transient": True, "error": {"message": "限频"}})
    with pytest.raises(lark.Transient):
        FeishuMail().collect(box.ctx)


def test_verify_in_the_same_thread(app, box):
    box.inbox += [mail("a", "2026-01-15 08:00"), mail("b", "2026-01-15 08:00", thread="t2")]
    box.sent += [mail("s", "2026-01-15 08:10", ME, thread="t2")]
    ask = lambda *ids: {"self": [{"事项": f"回复{i}", "来源": "邮件", "原消息id": i, "链接": "https://evil.example"} for i in ids]}
    kept, dropped, new = collect.verify(app, ask("a", "b", "nope", ""), NOW, {})
    assert [s["事项"] for s in kept] == ["回复a"] and not kept[0]["链接"] and kept[0]["出处"] == "邮件：li 01-15 08:00《合同》"
    assert dict(dropped)["回复b"].endswith("回复过邮件") and dict(dropped)["回复nope"] == dict(dropped)["回复"] == "找不到原消息"
    config.write_json(app.home / "state" / "self_reminded.json", new)
    assert collect.verify(app, ask("a"), NOW, {})[0] == [], "只提醒一次"
    assert [x["出处"] for x in collect.still_open(app, NOW, {}, set())] == [kept[0]["出处"]]
    note = brief.build(app, {"self": [{"标题": "回复a", "出处": kept[0]["出处"], "说明": "等确认"}]})
    assert "《合同》" in str(note.sections) and "evil" not in str(note.sections)


NEW = RESULT["new"][0]


@pytest.mark.parametrize("extra,merged,runs", [({"含邮件": False}, [], True), ({"含邮件": True}, [], False), ({}, [], False), ({"含邮件": False, "依据": "邮件：小李"}, [], False)])
def test_mail_suggestions_wait_for_you(app, monkeypatch, extra, merged, runs):
    monkeypatch.setattr(autorun, "WORKERS", 1)
    app.cfg = config.update({"brief": {"auto": True}})
    m = Fake("a")
    m.name = "feishu_mail"
    monkeypatch.setattr(sources, "BUILTIN", [m])
    monkeypatch.setattr(ledger, "review", lambda a: {"merged": merged, "gone": [], "order": [], "hints": [], "overview": ""})
    app.agent.replies = [["===JSON===\n" + json.dumps({**RESULT, "new": [{**NEW, **extra}]}, ensure_ascii=False) + "\n===END==="], [PLAN], [DONE]]
    collect.once(app)
    assert next(iter(app.board.cards.values()))["状态"] == ("完成" if runs else "建议")


def test_mark_spreads_through_updates_and_merges():
    got = {"feishu_mail": "1 封"}
    data = {"new": [{"id": "1", "标题": "甲"}, {"id": "2", "标题": "乙", "mail": True}, {"id": "3", "标题": "丙"}, {"id": "4", "标题": "丁"}], "merged": [{"id": "1", "并入": ["乙"]}, {"id": "4"}]}
    collect.mark_mail(data, {"updates": [{"id": "3", "进展": "x", "含邮件": True}]}, got)
    assert [x["id"] for x in data["new"] if x.get("mail")] == ["1", "2", "3"]
    assert not collect.from_mail({"含邮件": True}, {}), "没开邮箱的不受影响"


def test_off_by_default_and_agents_cannot_touch_mail(app, tmp_path):
    assert "feishu_mail" not in {s.name for s in sources.enabled(config.load())}
    for c in (plan_caps(app.cfg), exec_caps(app.cfg, "r1", tmp_path, False, [])):
        assert "lark-cli mail" in DENY and "lark-cli mail" in c.deny and not any("lark-cli mail" in x for x in c.commands)


def test_asked_once_after_upgrade(monkeypatch, capsys):
    from foreman import cli, setup
    monkeypatch.setattr(setup, "doctor", lambda: [(True, "版本", "x")])
    assert setup.offers() == "", "还没选过来源的由安装向导问"
    config.update({"sources": {"feishu_chat": {"enabled": True}}})
    cli.main(["doctor"])
    text = capsys.readouterr().out
    assert "👉 新增了信息源「飞书邮箱」" in text and text.count("👉") == 1 and "理赔" in text
    for on in (True, False):                           # 输出里给的两条命令都能直接用，用过就不再问
        config.save({"sources": {"feishu_chat": {"enabled": True}}})
        cmd = next(p for p in setup.offers().split("'") if p.startswith("{") and json.loads(p)["sources"]["feishu_mail"]["enabled"] is on)
        assert cli.main(["config", cmd, "--apply"]) == 0 and setup.offers() == ""
        assert {"feishu_chat"} <= {s.name for s in sources.enabled(config.load())}, "不影响原来开着的"
        assert ("feishu_mail" in {s.name for s in sources.enabled(config.load())}) is on


def test_wizard_choice_counts_as_asked():
    from foreman import setup
    row = next(x for x in setup.list_sources(config.load()) if x["name"] == "feishu_mail")
    assert row["ask"] and not row["recommended"] and not row["enabled"]
    setup.set_sources(["feishu_chat"])
    assert setup.offers() == ""


def test_check_reads_one(box, monkeypatch):
    assert FeishuMail().check(box.ctx) == "能读"
    box.ctx.shared.clear()
    monkeypatch.setattr(lark, "call", lambda a, **k: {"ok": False, "error": {"message": "mailbox not found"}})
    with pytest.raises(RuntimeError, match="mailbox not found"):
        FeishuMail().check(box.ctx)
