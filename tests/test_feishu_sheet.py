import csv
import io
from datetime import datetime

import pytest

from foreman import config, lark, setup, sources
from foreman.sources import feishu_sheet, tables
from foreman.sources.base import Ctx
from foreman.sources.feishu_sheet import FeishuSheet, compare, letter

URL = "https://example.feishu.cn/sheets/TOK"
FILE = {"name": "文件", "token": "TOK", "sheet_id": "", "url": URL}
GRID = [["名", "数", "备注"], ["甲", "1", "a"], ["乙", "2", "b"], ["丙", "3", "c"]]


class Lark:
    """假的飞书。sheets：{子表 id: 二维表格}；step：一次最多返回几行。"""

    def __init__(self, sheets):
        self.sheets, self.names, self.hidden, self.other, self.step, self.calls, self.kind = sheets, {}, set(), set(), 10**6, [], "sheet"

    def __call__(self, args, **k):
        self.calls.append(args)
        val = lambda f: args[args.index(f) + 1]
        if args[1] == "+node-get":
            return {"ok": True, "data": {"obj_type": self.kind}}
        if args[1] == "+workbook-info":
            return {"ok": True, "data": {"token": "TOK", "title": "文件", "sheets": [
                {"sheet_id": i, "sheet_name": self.names.get(i, f"表{i}"), "is_hidden": i in self.hidden, "resource_type": "bitable" if i in self.other else "sheet",
                 "row_count": len(g), "column_count": max(map(len, g), default=1)} for i, g in self.sheets.items()]}}
        assert args[1] == "+csv-get", f"只能读：{args}"
        a, b = (int("".join(c for c in x if c.isdigit())) for x in val("--range").split(":"))
        grid = self.sheets[val("--sheet-id")]
        end = min(b, a + self.step - 1)
        width, text = max(map(len, grid), default=1), io.StringIO()
        for row in grid[a - 1:end]:
            one = io.StringIO()
            csv.writer(one, lineterminator="\n").writerow([*row, *[""] * (width - len(row))])
            text.write(" " + one.getvalue())          # 真实返回里每行开头有个空格
        return {"ok": True, "data": {"annotated_csv": text.getvalue(), "row_indices": list(range(a, end + 1)), "has_more": end < b}}


@pytest.fixture
def fs(monkeypatch):
    f = Lark({"s1": [list(r) for r in GRID]})
    monkeypatch.setattr(lark, "call", f)
    return f


def take(tmp_path, t=FILE):
    ctx = Ctx(datetime(2026, 1, 15), datetime(2026, 1, 15, 8, 30), tmp_path / "day", config.load(), {"tables": [t]}, None)
    stat = FeishuSheet().collect(ctx)
    [f() for f in ctx.shared["commit"]]
    return stat, (tmp_path / "day" / "飞书电子表格" / "1.md").read_text("utf-8")


def rows(grid):
    return [[i, r] for i, r in enumerate(grid, 1)]


def test_first_read_then_no_change(fs, tmp_path):
    stat, text = take(tmp_path)
    assert stat == "1 张表 4 行，0 行有变化" and "第一次读" in text and "第 2 行：甲 | 1 | a" in text and "### 变化" not in text
    assert "没有变化。" in take(tmp_path)[1]


def test_edit_insert_delete_and_move(fs, tmp_path):
    take(tmp_path)
    fs.sheets["s1"] = [GRID[0], ["新", "9", "z"], ["丙", "3", "c"], ["甲", "1", "改了"]]
    stat, text = take(tmp_path)
    assert stat.endswith("3 行有变化")
    assert "- 第 4 行（甲 | 1 | 改了）" in text and "C 列「备注」：a → 改了" in text and "&range=A4" in text
    assert "- 新增第 2 行：新 | 9 | z" in text and "- 去掉了原来的第 3 行：乙 | 2 | b" in text and "丙" not in text.split("### 现有内容")[0]


@pytest.mark.parametrize("grid", [
    [["甲", "1", "a"], ["乙", "2", "b"]],                                  # 没有表头
    [["季度汇总"], [], ["名", "数"], ["甲", "1"], [], ["另一块"], ["x", "y"]],     # 标题、空行、好几块
    [["只有一列"], ["一"], ["二"]],
    [["", "1月", "2月"], ["甲", "3", "4"], ["乙", "5", "6"]],                # 交叉表
])
def test_any_layout(fs, tmp_path, grid):
    fs.sheets["s1"] = grid
    take(tmp_path)
    fs.sheets["s1"] = [["插到最前"], *grid[::-1]]
    stat, text = take(tmp_path)
    assert stat.endswith("1 行有变化") and "新增第 1 行：插到最前" in text, "调整顺序不算变化"


@pytest.mark.parametrize("at", [0, 1, 3])
def test_inserted_or_deleted_column_does_not_flood(at):
    wide = [[*r[:at], f"新{i}", *r[at:]] for i, r in enumerate(GRID)]
    for a, b in ((GRID, wide), (wide, GRID)):
        cols, changed, added, removed = compare(rows(a), rows(b))
        assert not (changed or added or removed) and len(cols) >= 3


def test_everything_changed_in_a_big_sheet_is_quick():
    a = [[f"n{i}", "同", str(i)] for i in range(4000)]
    b = [[f"n{i}", "同", str(i + 1)] for i in range(4000)]
    assert len(compare(rows(a), rows(b))[1]) == 4000


def test_which_sheets(fs, tmp_path):
    fs.sheets |= {"s2": [["二"]], "s3": [["三"]], "s4": [["四"]]}
    fs.hidden, fs.other = {"s3"}, {"s4"}
    text = take(tmp_path)[1]
    assert "## 表s1" in text and "## 表s2" in text and "## 表s3" not in text and "## 表s4" not in text
    assert "## 表s3" in take(tmp_path, {**FILE, "sheet_id": "s3"})[1], "明确指定的，隐藏了也读"
    fs.hidden, fs.names = {"s2"}, {"s1": "改名了"}
    text = take(tmp_path)[1]
    assert "不再有或被隐藏的子表：表s2" in text and "子表改名：表s1 → 改名了" in text and "这个子表是新出现的" in text


def test_reads_on_when_a_page_is_cut(fs, tmp_path):
    fs.step = 2
    fs.sheets["s1"] = [["名", "多行"], *([f"n{i}", 'a\nb,"c"'] for i in range(9))]
    stat, text = take(tmp_path)
    assert stat.startswith("1 张表 10 行") and '第 10 行：n8 | a b,"c"' in text


def test_large_sheet_is_trimmed_but_changes_are_not_lost(fs, tmp_path):
    fs.sheets = {"s1": [[f"n{i}", "长" * 200, "x"] for i in range(400)], "s2": [["小表"]]}
    text = take(tmp_path)[1]
    assert len(text) < tables.ROWS_CHARS + 1000 and "行没有列出" in text and "第 1 行：小表" in text
    fs.sheets["s1"][399] = ["n399", "长" * 200, "改了"]
    assert "x → 改了" in take(tmp_path)[1]


@pytest.mark.parametrize("limit", ["rows", "chars"])
def test_truncated_read_does_not_invent_rows(fs, tmp_path, monkeypatch, limit):
    monkeypatch.setattr(*((tables, "MAX_ROWS", 50) if limit == "rows" else (feishu_sheet, "MAX_CHARS", 100)))
    fs.step, fs.sheets["s1"] = 25, [[f"n{i}", str(i)] for i in range(300)]
    take(tmp_path)
    fs.sheets["s1"] = fs.sheets["s1"][20:]
    stat, text = take(tmp_path)
    assert stat.endswith("0 行有变化") and "没有读全" in text


def test_password_column_is_masked(fs, tmp_path):
    fs.sheets["s1"] = [["账号", "密码"], ["甲", "abcd1234"]]
    text = take(tmp_path)[1] + next((config.home() / "state" / "feishu_sheet").iterdir()).read_text("utf-8")
    assert "abcd1234" not in text and "甲" in text


def test_setup(fs):
    on = lambda: {s.name for s in sources.enabled(config.load())}
    with pytest.raises(ValueError, match="先指定"):
        setup.set_sources(["feishu_sheet"])
    assert setup.add_table(URL) == setup.add_table(URL) == [FILE] and "feishu_sheet" in on() and "feishu_base" not in on()
    assert setup.add_table("https://example.feishu.cn/wiki/W?sheet=s1")[1] == {**FILE, "name": "文件 / 表s1", "sheet_id": "s1", "url": "https://example.feishu.cn/wiki/W"}
    with pytest.raises(ValueError, match="子表不存在"):
        setup.add_table(URL + "?sheet=nope")
    fs.kind = "docx"
    with pytest.raises(ValueError, match="docx"):
        setup.add_table("https://example.feishu.cn/wiki/W")


def test_letter():
    assert [letter(i) for i in (0, 25, 26, 287, 701, 702)] == ["A", "Z", "AA", "KB", "ZZ", "AAA"]
