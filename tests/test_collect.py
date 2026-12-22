import json
from datetime import datetime, timedelta

import pytest

from foreman import config, lark, sources
from foreman.core import brief, collect, ledger
from foreman.core.app import App
from foreman.sources.base import Source
from foreman.sources.feishu_chat import FeishuChat


class Fake(Source):
    def __init__(self, name, fail=False):
        self.name, self.title, self.fail, self.material, self.starts = name, f"来源{name}", fail, f"- {name}.md：材料", []

    def collect(self, ctx):
        self.starts.append(ctx.start)
        if self.fail:
            raise (self.fail if isinstance(self.fail, type) else RuntimeError)("没取到")
        ctx.write(f"{self.name}.md", "密码: abcd1234")
        return "1 条"


RESULT = {"new": [{"标题": "写清单", "任务说明": "x", "下一步": "有人等", "优先级": "P0", "定级理由": "明天要用", "类型": "代码"}],
          "updates": [], "revive": [], "done": [], "self": [{"事项": "确认排期", "来源": "记忆", "简述": "今天截止"}], "brief": "全文"}


@pytest.fixture
def srcs(monkeypatch):
    a, b = Fake("a"), Fake("b")
    monkeypatch.setattr(sources, "BUILTIN", [a, b])
    monkeypatch.setattr(ledger, "review", lambda app: {"merged": [], "gone": [], "order": [], "hints": [], "overview": "概览"})
    return a, b


def reply(app, res=RESULT, n=1):
    app.agent.replies += [["===JSON===\n" + json.dumps(res, ensure_ascii=False) + "\n===END==="] for _ in range(n)]


def heads(note):
    return [h for h, _ in note.sections]


def test_one_source_failing_does_not_stop_others(app, srcs):
    a, b = srcs
    b.fail = True
    reply(app, n=2)
    note = collect.once(app)
    assert "来源b今天没取到，下次会补上" in str(note.sections[-1]) and "- a.md" in app.agent.runs[0]["prompt"] and "- b.md" not in app.agent.runs[0]["prompt"]
    day = next((app.home / "data").iterdir())
    assert "abcd1234" not in (day / "a.md").read_text("utf-8"), "落盘前脱敏"
    b.fail = False
    collect.once(app)
    assert b.starts[1] == b.starts[0] and a.starts[1] > a.starts[0], "失败的来源下次从原来的地方补"


def test_all_failing_retries_then_notifies(app, srcs):
    for s in srcs:
        s.fail = True
    waits = []
    assert collect.run(app, sleep=waits.append) is False
    assert waits == [600, 600] and len(app.notifier.sent) == 1 and app.notifier.sent[0].kind == "err"


def test_retry_succeeds_same_day(app, srcs):
    for s in srcs:
        s.fail = True

    def fix(_):
        for s in srcs:
            s.fail = False
    reply(app)
    assert collect.run(app, sleep=fix) and app.notifier.sent[-1].title.startswith("☀️")


def test_rate_limited_source_is_refetched_before_the_brief(app, srcs):
    a, b = srcs
    a.fail, b.needs = lark.Transient, ("a",)
    b.fail = True
    waits = []

    def fix(s):
        waits.append(s)
        a.fail = b.fail = False
    reply(app)
    assert collect.run(app, sleep=fix) and waits == [600]
    assert "没取到" not in str(app.notifier.sent[-1].sections) and len(app.agent.runs) == 1


def test_permission_failure_does_not_delay_the_brief(app, srcs):
    srcs[1].fail = True
    waits = []
    reply(app)
    assert collect.run(app, sleep=waits.append) and waits == []


def test_dry_run_changes_nothing(app, srcs):
    reply(app)
    note = collect.once(app, dry=True)
    assert "写清单" in str(note.sections) and not app.board.cards and not app.notifier.sent
    assert not (app.home / "state" / "collect.json").exists() and not (app.home / "state" / "self_reminded.json").exists()


def test_reminder_is_committed_only_when_delivered(app, srcs):
    app.notifier.ok = False
    reply(app, n=3)
    assert "确认排期" in str(collect.once(app).sections)
    app.notifier.ok = True
    assert "确认排期" in str(collect.once(app).sections), "没发出去不算提醒过"
    assert "确认排期" not in str(collect.once(app).sections), "发出去之后只提醒一次"


def test_new_question_reminds_again(app, monkeypatch):
    now = datetime(2026, 1, 15, 8, 30)
    config.write_json(app.home / "state" / "self_reminded.json", {"om_old": {"事项": "回复排期", "date": "2026-01-14", "at": "2026-01-14T08:30:00"}})
    msgs = {"om_old": "2026-01-13 17:00", "om_new": "2026-01-14 18:00", "om_early": "2026-01-14 08:00", "om_bot": "2026-01-14 18:00"}
    monkeypatch.setattr(FeishuChat, "find", lambda self, ctx, mid: {"message_id": mid, "create_time": msgs[mid], "message_app_link": "L",
                        "sender": {"sender_type": "app" if mid == "om_bot" else "user"}} if mid in msgs else None)
    monkeypatch.setattr(FeishuChat, "handled", lambda self, ctx, ask: "")
    ask = lambda mid: collect.verify(app, {"self": [{"事项": "回复排期", "来源": "聊天", "原消息id": mid}]}, now, {})
    assert [len(ask(m)[0]) for m in ("om_old", "om_early", "om_new", "om_bot", "om_none")] == [0, 0, 1, 0, 0]
    monkeypatch.setattr(FeishuChat, "handled", lambda self, ctx, ask: "你回复过")
    assert ask("om_new")[1] == [("回复排期", "你回复过")]


def test_code_suggestion_needs_repo(app, srcs):
    reply(app)
    collect.once(app)
    assert next(iter(app.board.cards.values()))["类型"] == "文档分析"
    assert "不要提需要改代码的建议" in app.agent.runs[0]["prompt"]


@pytest.mark.parametrize("patch,first,has", [({}, "🆕", True), ({"sections": ["self", "new"], "detail": "简要"}, "🙋", False),
                                             ({"sections": ["new"], "detail": "详细"}, "🆕", True)])
def test_brief_layout_follows_config(app, patch, first, has):
    config.update({"brief": patch})
    app = App(config.load(), board=app.board, notifier=app.notifier, agent=app.agent)
    note = brief.build(app, brief.SAMPLE)
    assert heads(note)[0].startswith(first) and ("<font" in str(note.sections)) == has
    if patch.get("sections"):
        assert len(note.sections) == len(patch["sections"])


def test_preference_reaches_prompt_but_not_rules(app, srcs):
    config.update({"brief": {"preference": "多关注客户 A", "max_new": 1}, "ignore_rules": ["审批提醒"], "profile": {"role": "产品经理"}})
    app = App(config.load(), board=app.board, notifier=app.notifier, agent=app.agent)
    reply(app, {**RESULT, "new": RESULT["new"] * 3})
    collect.once(app, dry=True)
    p = app.agent.runs[0]["prompt"]
    assert "多关注客户 A" in p and "审批提醒" in p and "产品经理" in p and "最多 1 条" in p
    assert p.index("多关注客户 A") < p.index("===JSON==="), "输出格式写在偏好之后，以格式为准"


def test_chat_pages_are_fetched_one_by_one(app, monkeypatch, tmp_path):
    import time
    from foreman.sources import feishu_chat
    from foreman.sources.base import Ctx
    monkeypatch.setattr(feishu_chat, "PAGE_GAP", 0)
    seen = []

    def call(args, **k):
        assert "--page-all" not in args
        tok = args[args.index("--page-token") + 1] if "--page-token" in args else ""
        seen.append(tok)
        return {"ok": True, "data": {"messages": [{"message_id": f"m{tok}", "chat_name": "大群" if tok == "t1" else "项目群"}],
                                     "has_more": len(seen) < 3, "page_token": f"t{len(seen)}"}}
    monkeypatch.setattr(lark, "call", call)
    app.cfg["chat_blacklist"] = ["大群"]
    now = datetime.now()
    ctx = Ctx(now, now, tmp_path, app.cfg, {}, app.agent, {}, time.monotonic() + 60)
    assert [m["message_id"] for m in FeishuChat()._search(ctx, now, 10)] == ["m", "mt2"] and seen == ["", "t1", "t2"]


def test_chat_survives_losing_side_queries(app, monkeypatch, tmp_path):
    import time
    from foreman.sources.base import Ctx

    def search(self, ctx, start, pages, *extra):
        if extra:
            raise lark.Transient("限频")
        return [{"message_id": "m1", "content": "你好"}]
    monkeypatch.setattr(FeishuChat, "_search", search)
    now = datetime.now()
    ctx = Ctx(now, now, tmp_path, app.cfg, {}, app.agent, {"me": "me"}, time.monotonic() + 60)
    assert FeishuChat().collect(ctx).startswith("1 条（") and "你好" in (tmp_path / "聊天.md").read_text("utf-8")
    assert "更保守" in (tmp_path / "近3天与你相关.md").read_text("utf-8")
