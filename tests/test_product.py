"""产物的阅读体验：篇幅、速读通知、云空间链接。"""
import pytest

from foreman import config, lark
from foreman.boards import drive
from foreman.core import flow, product
from foreman.notify.base import Note
from foreman.notify.feishu_webhook import FeishuWebhook

DONE = """===DELIVERY===
续报率提升，可以下结论
要你做：定 GMV 能接受降多少
- **要你做**：看终版
| 产品 | 提升 |
|---|:--:|
| 甲 | **+2.6** |
| 乙 | +4.4 |
- 样本够
===FACTS==="""
LONG, SHORT = "<p>" + "长" * 1100 + "</p>", "<p>短</p><details><summary>依据</summary>" + "长" * 1100 + "</details>"


def test_visible_counts_only_what_shows_on_open():
    page = ("<title>不算</title><style>p{}</style><p>一 二<br>三</p><details><summary>标题</summary><p>藏</p><details><summary>藏</summary>藏</details></details>"
            "<details open><summary>开</summary>着</details><svg><text>图</text></svg><script>x</script><p>尾</p>")
    assert product.visible(page) == len("一二三标题开着尾")


def test_digest_keeps_unformatted_text():
    d = product.digest("做完了\n- 要点\n随便一行")
    assert d["head"] == "做完了" and d["rest"] == ["要点", "随便一行"] and not d["todo"] and not d["table"]


def test_note_is_readable_without_opening_the_card(app):
    n = product.note(DONE.split("===")[2], brief=False)
    assert n["body"] == "续报率提升，可以下结论" and "GMV" in n["focus"] and "看终版" in n["focus"]
    assert n["table"] == [["产品", "提升"], ["甲", "+2.6"], ["乙", "+4.4"]] and n["fold"] == "- 样本够"
    els = FeishuWebhook(app.board).render(Note(title="t", card="r1", link="https://example.com/p", **n))["body"]["elements"]
    assert [e["tag"] for e in els] == ["markdown", "column_set", "table", "collapsible_panel", "column_set"]
    btns = [c["elements"][0] for c in els[-1]["columns"]]
    assert btns[0]["behaviors"][0]["default_url"] == "https://example.com/p" and btns[0]["type"] == "primary_filled" and btns[1]["type"] == "default"
    assert set(product.note(DONE.split("===")[2], brief=True)) == {"body"}


@pytest.fixture
def ready(app, card):
    """执行到交付前一步的卡片。"""
    app.save("r1", {"session": "s", "phase": "plan_review"})
    d = app.project / "r1"
    d.mkdir(parents=True)
    app.page = d / "产物.html"
    app.page.write_text(SHORT, "utf-8")
    return card


def test_product_link_goes_to_note_and_card_and_is_reused(app, ready):
    calls = []
    app.board.host = lambda path, name, token="": calls.append((path.name, name, token)) or {"token": "T", "url": "https://example.com/p"}
    app.agent.replies = [[DONE], [DONE]]
    flow.poll(app)
    n = app.notifier.inner.sent[-1]
    assert n.link == "https://example.com/p" and n.table and "https://example.com/p" in ready["最新进展"]
    assert "- 甲｜" in ready["最新进展"] and "|---" not in ready["最新进展"]
    ready.update({"状态": "交给 agent", "我的反馈": "改短点"})
    flow.poll(app)
    assert calls == [("产物.html", "测试卡", ""), ("产物.html", "测试卡", "T")], "返工覆盖原文件，链接不变"


def test_delivery_survives_drive_failure(app, ready):
    def boom(*a):
        raise RuntimeError("没有权限")
    app.board.host = boom
    app.agent.replies = [[DONE]]
    flow.poll(app)
    n = app.notifier.inner.sent[-1]
    assert ready["状态"] == "完成" and not n.link and "文件" in n.how


def test_formal_report_opens_the_doc(app, ready):
    app.save("r1", {"session": "s", "phase": "plan_review", "docs": ["DOC1"]})
    app.board.host = lambda *a: {"token": "T", "url": "https://example.com/p"}
    app.agent.replies = [["===DELIVERY===\n写好了\nLINK: https://example.com/docx/DOC1\n===FACTS==="]]
    flow.poll(app)
    assert app.notifier.inner.sent[-1].link.endswith("DOC1")


def test_long_page_is_trimmed_once(app, ready):
    app.page.write_text(LONG, "utf-8")
    steps = [lambda: None, lambda: app.page.write_text(SHORT, "utf-8")]
    app.agent.during = lambda: steps.pop(0)()
    app.agent.replies = [[DONE], [DONE.replace("续报率提升", "精简后")]]
    flow.poll(app)
    assert len(app.agent.runs) == 2 and "1100 字" in app.agent.runs[1]["prompt"] and app.agent.runs[1]["resume"]
    assert app.notifier.inner.sent[-1].body.startswith("精简后")


def test_failed_trim_delivers_the_original(app, ready):
    app.page.write_text(LONG, "utf-8")

    def go():
        if len(app.agent.runs) == 2:
            app.page.write_text("改坏了", "utf-8")
            raise RuntimeError("超时")
    app.agent.during = go
    app.agent.replies = [[DONE]]
    flow.poll(app)
    assert ready["状态"] == "完成" and app.page.read_text("utf-8") == LONG


def test_no_limit_means_no_trim(app, ready):
    app.cfg["product"]["max_chars"] = 0
    app.page.write_text(LONG, "utf-8")
    app.agent.replies = [[DONE]]
    flow.poll(app)
    assert len(app.agent.runs) == 1 and "尽量短" in flow.rules(app)


@pytest.mark.parametrize("bad", [{"product": {"max_chars": 50}}, {"product": {"max_chars": True}}, {"notify": {"product": "全文"}}])
def test_bad_settings_are_rejected(bad):
    with pytest.raises(ValueError):
        config.update(bad)


# ---- 云空间
class Drive:
    def __init__(self):
        self.folders, self.files, self.calls = [], [], []

    def __call__(self, args, **k):
        self.calls.append(args[1])
        val = lambda f: args[args.index(f) + 1] if f in args else ""
        if args[1] == "+create-folder":
            self.folders.append(f"D{self.calls.count('+create-folder')}")
            return {"ok": True, "data": {"folder_token": self.folders[-1]}}
        if val("--folder-token") not in self.folders:
            return {"ok": False, "error": {"code": 1061044}}
        old = val("--file-token")
        if old and old not in self.files:
            return {"ok": False, "error": {"code": 1061001}}
        if not old:
            self.files.append(f"F{len(self.files)}")
        t = old or self.files[-1]
        self.name = val("--name")
        return {"ok": True, "data": {"file_token": t, "url": f"https://example.com/file/{t}"}}


def test_everything_lands_in_one_folder(monkeypatch, tmp_path):
    d, f = Drive(), tmp_path / "产物.html"
    monkeypatch.setattr(lark, "call", d)
    a = drive.put(f, "甲/乙：报告")
    assert d.name == "甲 乙：报告.html"
    drive.put(f, "丙")
    assert d.calls.count("+create-folder") == 1
    assert drive.put(f, "甲", a["token"]) == a and len(d.files) == 2, "覆盖不产生新文件"
    d.files.remove(a["token"])
    assert drive.put(f, "甲", a["token"])["token"] != a["token"], "原文件被删了就另存"
    d.folders.clear()
    drive.put(f, "丁")
    assert d.folders == ["D2"], "文件夹被删了就重建"
