import json
import sys
import time

import pytest

from foreman import cli, config, lark, setup, sources
from foreman.core import collect, ledger
from foreman.sources import commands
from foreman.sources.base import Ctx
from foreman.sources.commands import Commands


def py(code, *args):
    return [sys.executable, "-c", code, *args]


def item(name, code, *args, note=""):
    return {"name": name, "command": py(code, *args), "note": note}


def take(tmp_path, *items, **k):
    ctx = Ctx(None, None, tmp_path / "day", config.load(), {"items": list(items)}, None, **k)
    return Commands().collect(ctx), [f.read_text("utf-8") for f in sorted((tmp_path / "day" / "自定义命令").iterdir())]


def test_output_becomes_material_and_args_are_not_shell(tmp_path):
    stat, (text,) = take(tmp_path, item("待办", "import sys; print('三条', sys.argv[1])", "a b; echo $HOME | 'x'"))
    assert stat == "1 条命令" and text == "# 待办\n\n三条 a b; echo $HOME | 'x'\n"


def test_secrets_are_masked_and_long_output_is_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "CHARS", 50)
    _, (a, b, c) = take(tmp_path, item("甲", "print('token: abcd1234')"), item("乙", "print('字' * 80)"), item("丙", ""))
    assert "abcd1234" not in a and b.count("字") == 50 + 2 and "共 80 字" in b and "（没有输出）" in c


def test_one_failure_is_told_apart_from_empty(tmp_path):
    stat, (a, b) = take(tmp_path, item("坏的", "import sys; sys.exit('没登录')"), item("好的", "print(1)"))
    assert stat == "1 条命令（没取到：坏的）" and "这次没取到" in a and "没登录" in a and "没取到" not in b


def test_all_failed(tmp_path):
    with pytest.raises(RuntimeError, match="没登录") as e:
        take(tmp_path, item("坏的", "import sys; sys.exit('没登录')"))
    assert not isinstance(e.value, lark.Transient)
    with pytest.raises(RuntimeError, match="启动不了"):
        take(tmp_path, {"name": "没有", "command": ["/no/such/program"]})
    with pytest.raises(lark.Transient, match="时间上限"):
        take(tmp_path, item("晚了", "print(1)"), deadline=0)


def test_timeout_is_transient():
    begin = time.monotonic()
    with pytest.raises(lark.Transient, match="还没结束"):
        commands.run(py("import time; time.sleep(30)"), 0.5)
    assert time.monotonic() - begin < 10


def test_setup_runs_first_then_saves(capsys):
    on = lambda: [s.name for s in sources.enabled(config.load())]
    items = lambda: config.load()["sources"]["commands"]["items"]
    assert "commands" not in on(), "默认不开"
    with pytest.raises(ValueError, match="先登记"):
        setup.set_sources(["commands"])
    with pytest.raises(RuntimeError):
        setup.add_command("待办", py("raise SystemExit(3)"))
    with pytest.raises(ValueError, match="找不到"):
        setup.add_command("待办", ["no-such-command-here"])
    assert "commands" not in on(), "跑不通就不登记"
    assert cli.main(["setup", "command", "待办", "--note", "有就提", "--", *py("print('两条')")]) == 0
    assert "两条" in capsys.readouterr().out and "commands" in on() and items()[0]["note"] == "有就提"
    setup.add_command("别的", py("print(1)"))
    setup.add_command("待办", py("print(2)"), "改了")
    assert [(x["name"], x["note"]) for x in items()] == [("待办", "改了"), ("别的", "")], "同名的原地更新"


@pytest.mark.parametrize("bad", [{"name": "x"}, {"command": ["a"]}, {"name": "x", "command": "a b"}, {"name": "x", "command": []}])
def test_config_rejects_bad_items(bad):
    with pytest.raises(ValueError, match="自定义命令"):
        config.update({"sources": {"commands": {"items": [bad]}}})


def test_note_goes_to_prompt_not_material(app, monkeypatch):
    app.cfg = config.update({"preplan": False, "sources": {"commands": {"enabled": True, "items": [item("待办", "print('输出')", note="有没人处理的就提建议")]}}})
    monkeypatch.setattr(sources, "BUILTIN", [Commands()])
    monkeypatch.setattr(ledger, "review", lambda app: {"merged": [], "gone": [], "order": [], "hints": [], "overview": ""})
    app.agent.replies.append(["===JSON===\n" + json.dumps({"new": [], "brief": ""}) + "\n===END==="])
    collect.once(app, dry=True)
    assert "1.md「待办」，用户的说明：有没人处理的就提建议" in app.agent.runs[0]["prompt"]
    text = next((config.home() / "data").glob("*/自定义命令/1.md")).read_text("utf-8")
    assert "输出" in text and "提建议" not in text
