"""飞书看板：老看板的「收起」改名为「搁置/归档」。"""
import json

import pytest

from foreman import lark
from foreman.boards.feishu import VIEWS, FeishuBoard, provision
from foreman.core import ledger
from foreman import config

CFG = {"base_token": "B", "table_id": "T", "url": "u", "base_url": "https://example.com/base/B"}


class Feishu:
    """只模拟用到的几条命令。和真的一样：读不存在的列不报错，只是不返回。"""
    def __init__(self, *fields, show=("标题", "进度")):
        self.fields, self.show, self.calls, self.fail = {f"f{i}": n for i, n in enumerate(fields)}, list(show), [], ""

    def __call__(self, args, **k):
        cmd, val = args[1], lambda f: args[args.index(f) + 1]
        self.calls.append(cmd)
        if cmd == self.fail:
            return {"ok": False, "error": "断网"}
        d = {}
        if cmd == "+record-list":
            fs = [a for f, a in zip(args, args[1:]) if f == "--field-id" and a in self.fields.values()]
            d = {"record_id_list": ["r1"], "fields": fs, "data": [[True if n in ("收起", "搁置/归档") else None for n in fs]]}
        elif cmd == "+field-list":
            d = {"fields": [{"id": i, "name": n} for i, n in self.fields.items()]}
        elif cmd == "+field-update":
            old, new = self.fields[val("--field-id")], json.loads(val("--json"))["name"]
            self.fields[val("--field-id")] = new
            self.show = [new if x == old else x for x in self.show]
        elif cmd == "+view-list":
            d = {"views": [{"name": n, "id": n, "type": t} for n, t, _ in VIEWS]}
        elif cmd == "+view-get-visible-fields":
            d = {"visible_fields": self.show}
        elif cmd == "+view-set-visible-fields":
            self.show = json.loads(val("--json"))["visible_fields"]
        elif cmd == "+view-set-filter":
            used = {c[0] for c in json.loads(val("--json"))["conditions"]}
            assert used <= set(self.fields.values()), "筛选用到了不存在的列"
        return {"ok": True, "data": d}


def use(monkeypatch, fs):
    monkeypatch.setattr(lark, "call", fs)
    return fs


def test_old_board_is_renamed_on_first_read(monkeypatch):
    fs = use(monkeypatch, Feishu("标题", "状态", "收起", show=("标题", "我加的列", "进度")))
    b = FeishuBoard({"board": CFG})
    assert b.read()[0]["搁置/归档"] is True, "搁置过的卡不能冒出来"
    assert fs.show == ["标题", "搁置/归档", "我加的列", "进度"], "紧跟标题，用户自己加的显示项保留"
    fs.calls.clear()
    b.read()
    assert fs.calls == ["+record-list"], "改过一次就不再动看板"


def test_interrupted_upgrade_starts_over(monkeypatch):
    fs = use(monkeypatch, Feishu("标题", "状态", "收起"))
    fs.fail = "+view-set-visible-fields"
    with pytest.raises(RuntimeError):
        FeishuBoard({"board": CFG}).read()
    assert "收起" in fs.fields.values()
    fs.fail = ""
    assert FeishuBoard({"board": CFG}).read()[0]["搁置/归档"] is True and fs.show[1] == "搁置/归档"


def test_missing_column_is_an_error(monkeypatch):
    use(monkeypatch, Feishu("标题", "状态"))
    with pytest.raises(RuntimeError, match="没有「搁置/归档」"):
        FeishuBoard({"board": CFG}).read()


def test_setup_board_on_old_board(monkeypatch):
    fs = use(monkeypatch, Feishu("标题", "状态", "收起"))
    provision("主动助理", CFG, lambda c: None)
    assert "搁置/归档" in fs.fields.values() and fs.show[:2] == ["标题", "搁置/归档"]


def test_old_ledger_is_read_with_new_name():
    config.write_json(config.home() / "state" / "global.json", {"cards": {"r1": {"收起": True}}})
    assert ledger.load()["cards"]["r1"] == {"搁置/归档": True}
