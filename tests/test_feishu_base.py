import json
from datetime import datetime

import pytest

from foreman import config, lark, setup, sources
from foreman.core import collect, ledger
from foreman.sources import tables
from foreman.sources.base import Ctx
from foreman.sources.feishu_base import FeishuBase

URL = "https://example.feishu.cn/base/B?table=tblA&view=vewA"
TABLE = {"name": "文件 / 表", "primary": "f0", "base_token": "B", "table_id": "tblA", "view_id": "vewA", "url": URL}


class Lark:
    """假的飞书。cols：{列名: 类型}，第一列是主字段；rows 是读取范围里的，rest 是范围外但还在表里的。"""

    def __init__(self, cols, rows):
        self.cols, self.rows, self.rest, self.calls, self.fail, self.flip = cols, rows, {}, [], "", False

    def table(self, rows, more=False, lost=()):
        rows = {**rows, **{r: [None] * len(self.cols) for r in lost}}
        turn = (lambda x: list(x)[::-1]) if self.flip else list          # 主字段不一定排在第一列
        return {"ok": True, "data": {"fields": turn(self.cols), "field_type_list": turn(self.cols.values()), "field_id_list": turn(f"f{i}" for i in range(len(self.cols))),
                                     "record_id_list": list(rows), "data": [turn(r) for r in rows.values()], "has_more": more, "record_not_found": list(lost)}}

    def __call__(self, args, **k):
        self.calls.append(args)
        val = lambda f, d="0": args[args.index(f) + 1] if f in args else d
        if args[1] == "+get-user":
            return {"ok": True, "data": {"user": {"open_id": "ou_me"}}}
        if args[1] == "+node-get":
            return {"ok": True, "data": {"obj_type": "bitable"}}
        if args[1] == "+url-resolve":
            return {"ok": True, "data": {"base_token": "B", "block_id": "tblA", "title": "文件"}}
        if args[1] == "+table-get":
            return {"ok": True, "data": {"table": {"id": "tblA", "name": "表", "primary_field": "f0"}}}
        if args[1] == "+record-get":
            ids = [b for a, b in zip(args, args[1:]) if a == "--record-id"]
            return self.table({r: self.rest[r] for r in ids if r in self.rest}, lost=[r for r in ids if r not in self.rest])
        assert args[1] == "+record-list", f"只能读：{args}"
        if self.fail and self.fail in args:
            return {"ok": False, "error": {"message": "没有权限"}}
        i, n = int(val("--offset")), int(val("--limit"))
        return self.table(dict(list(self.rows.items())[i:i + n]), i + n < len(self.rows))


PERSON = lambda i, n: [{"id": i, "name": n}]
SHAPES = {     # 结构各不相同的表：（列, 记录, 改动后的记录, 应看到的变化）
    "有人员和选项": ({"事项": "text", "阶段": "select", "参与": "user"}, ["甲", ["一"], PERSON("ou_me", "我")], ["甲", ["二"], PERSON("ou_me", "我")], "阶段：一 → 二"),
    "只有数字和勾选": ({"品名": "text", "数量": "number", "盘点": "checkbox"}, ["甲", 12, False], ["甲", 3.5, True], "数量：12 → 3.5"),
    "日期和地点": ({"日期": "datetime", "地点": "location"}, ["2026-01-05T00:00:00.000+08:00", {"full_address": "东门"}],
              ["2026-01-05T14:30:00.000+08:00", {"full_address": "东门"}], "日期：2026-01-05 → 2026-01-05 14:30"),
    "只有一列": ({"随手记": "text"}, ["甲"], ["乙"], "随手记：甲 → 乙"),
    "关联和附件": ({"名称": "text", "关联": "link", "附件": "attachment"}, ["甲", [{"id": "r9"}], None], ["甲", [{"id": "r9"}], [{"name": "a.pdf"}]], "附件：（空） → a.pdf"),
}


def fake(monkeypatch, cols, rows):
    f = Lark(cols, rows)
    monkeypatch.setattr(lark, "call", f)
    return f


def take(tmp_path, which=(TABLE,), commit=True):
    ctx = Ctx(datetime(2026, 1, 15), datetime(2026, 1, 15, 8, 30), tmp_path / "day", config.load(), {"tables": list(which)}, None)
    stat = FeishuBase().collect(ctx)
    if commit:
        [f() for f in ctx.shared["commit"]]
    return stat, *(tmp_path / "day" / "飞书多维表格" / "1.md").read_text("utf-8").split("## 现有记录")


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("view", ["vewA", ""])
def test_any_table_shape(monkeypatch, tmp_path, shape, view):
    cols, before, after, want = SHAPES[shape]
    f, t = fake(monkeypatch, cols, {"r1": before}), {**TABLE, "view_id": view}
    stat, head, body = take(tmp_path, [t])
    assert stat == "1 张表 1 条，0 条有变化" and "第一次读" in head and f"&record=r1" in body
    assert ("你在「参与」" in body) == ("参与" in cols)
    assert all(("--view-id" in c) == bool(view) for c in f.calls if c[1] == "+record-list")
    f.rows = {"r1": after}
    stat, head, _ = take(tmp_path, [t])
    assert stat.endswith("1 条有变化") and want in head
    assert "记录没有变化。" in take(tmp_path, [t])[1]


def test_added_moved_out_and_deleted(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "值": "number"}, {"r1": ["甲", 1], "r2": ["乙", 1], "r3": ["丙", 1]})
    take(tmp_path)
    f.rows, f.rest = {"r1": ["甲", 1], "r4": ["丁", 1]}, {"r2": ["乙", 2]}
    stat, head, _ = take(tmp_path)
    lines = {l[2]: l for l in head.splitlines() if l.startswith("- ")}
    assert stat.endswith("3 条有变化") and lines["丁"].endswith("新出现") and lines["乙"].endswith("不在读取范围内了") and lines["丙"].endswith("已从表里删除")
    assert "值：1 → 2" in head


def test_column_changes_do_not_flood(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "旧": "text"}, {f"r{i}": [f"n{i}", "x"] for i in range(5)})
    take(tmp_path)
    f.cols = {"名": "text", "新": "text"}
    stat, head, _ = take(tmp_path)
    assert stat.endswith("0 条有变化") and "新增的列：新" in head and "不再有的列：旧" in head


def test_self_changing_columns_are_shown_but_not_changes(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "剩余天数": "formula", "更新": "updated_at"}, {"r1": ["甲", 3, "2026-01-01T10:00:00+08:00"]})
    take(tmp_path)
    f.rows = {"r1": ["甲", 2, "2026-01-02T10:00:00+08:00"]}
    stat, _, body = take(tmp_path)
    assert stat.endswith("0 条有变化") and "剩余天数：2" in body


def test_title_is_the_primary_field(monkeypatch, tmp_path):
    fake(monkeypatch, {"名": "text", "备注": "text"}, {"r1": ["甲", "别的"]}).flip = True
    assert "### 甲 " in take(tmp_path)[2]


def test_large_table(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "文": "text"}, {f"r{i}": [f"n{i}", "长" * 500] for i in range(450)})
    stat, _, body = take(tmp_path)
    assert "450 条" in stat and len(body) < tables.ROWS_CHARS + 200 and "条记录没有列出" in body
    f.rows["r449"] = ["n449", "改了"]
    stat, head, _ = take(tmp_path)
    assert stat.endswith("1 条有变化") and "→ 改了" in head, "现状没列出的记录，变化也要报"


def test_truncated_read_does_not_invent_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(tables, "MAX_ROWS", 200)
    f = fake(monkeypatch, {"名": "text"}, {f"r{i}": [f"n{i}"] for i in range(450)})
    take(tmp_path)
    f.rows = dict(list(f.rows.items())[100:])
    stat, head, _ = take(tmp_path)
    assert stat.endswith("0 条有变化") and "没有读全" in head


def test_unsent_changes_are_kept_and_secrets_masked(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "值": "text"}, {"r1": ["密码: abcd1234", "1"]})
    take(tmp_path)
    assert "abcd1234" not in next((config.home() / "state" / "feishu_base").iterdir()).read_text("utf-8")
    f.rows = {"r1": ["密码: abcd1234", "2"]}
    assert "值：1 → 2" in take(tmp_path, commit=False)[1] and "值：1 → 2" in take(tmp_path)[1], "上次没成，这次还要报"


def test_one_of_several_failing(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text"}, {"r1": ["甲"]})
    f.fail = "tblZ"
    bad = {**TABLE, "table_id": "tblZ", "name": "坏的"}
    assert take(tmp_path, [TABLE, bad])[0] == "1 张表 1 条，0 条有变化（没取到：坏的）"
    with pytest.raises(RuntimeError, match="没有权限"):
        take(tmp_path, [bad])


def test_setup(monkeypatch):
    fake(monkeypatch, {"名": "text"}, {})
    on = lambda: {s.name for s in sources.enabled(config.load())}
    with pytest.raises(ValueError, match="先指定"):
        setup.set_sources(["feishu_base"])
    assert "feishu_base" not in on(), "默认不开"
    setup.add_table(URL)
    assert setup.add_table(URL) == [TABLE] and "feishu_base" in on()
    assert len(setup.add_table("https://example.feishu.cn/wiki/W?table=tblA")) == 2, "不带视图是另一种读取范围"
    setup.set_sources(["feishu_chat"])
    assert "feishu_base" not in on() and len(setup.tables(config.load(), "feishu_base")) == 2, "关掉来源不丢登记"
    config.update({"board": {"table_id": "tblA"}})
    with pytest.raises(ValueError, match="自己的看板"):
        setup.add_table(URL)


@pytest.mark.parametrize("url", ["https://example.com/wiki/A?table=tblA", "https://example.feishu.cn/docx/A", "https://example.feishu.cn/base/A?table=blkA", "https://example.feishu.cn/base/A"])
def test_setup_rejects_other_links(monkeypatch, url):
    fake(monkeypatch, {"名": "text"}, {})
    with pytest.raises(ValueError):
        setup.add_table(url)


@pytest.mark.parametrize("dry", [True, False])
def test_snapshot_moves_only_with_a_real_brief(app, monkeypatch, dry):
    fake(monkeypatch, {"名": "text"}, {"r1": ["甲"]})
    app.cfg = config.update({"preplan": False, "sources": {"feishu_base": {"enabled": True, "tables": [TABLE]}}})
    monkeypatch.setattr(sources, "BUILTIN", [FeishuBase()])
    monkeypatch.setattr(ledger, "review", lambda app: {"merged": [], "gone": [], "order": [], "hints": [], "overview": ""})
    app.agent.replies.append(["===JSON===\n" + json.dumps({"new": [], "brief": ""}) + "\n===END==="])
    collect.once(app, dry=dry)
    assert (config.home() / "state" / "feishu_base").exists() is not dry


def test_password_column_is_masked(monkeypatch, tmp_path):
    f = fake(monkeypatch, {"名": "text", "密码": "text"}, {"r1": ["甲", "abcd1234"]})
    take(tmp_path)
    f.rows = {"r1": ["乙", "wxyz5678"]}
    text = "".join(take(tmp_path)) + next((config.home() / "state" / "feishu_base").iterdir()).read_text("utf-8")
    assert "abcd1234" not in text and "wxyz5678" not in text and "名：甲 → 乙" in text
