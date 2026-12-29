import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from foreman import __version__, agents, cli, config, install, osal, upgrade
from test_preplan import collected

ROOT = Path(__file__).resolve().parent.parent
LOG = "# 更新记录\n\n## 9.1.0\n- 新功能乙\n- 要你做：点一下授权\n\n## 9.0.0\n- 新功能甲\n{stop}\n## 0.0.1\n- 很早的\n"
NOW = datetime(2026, 1, 15, 9)


class Shell:
    """假的插件市场：latest 是发布内容，update 之后才「装上」。"""
    def __init__(self, root: Path):
        self.root, self.updated, self.looked, self.offline = root, 0, 0, False

    def refresh_plugin(self):
        self.looked += 1
        if self.offline:
            raise RuntimeError("连不上 GitHub")
        return self.root

    def update_plugin(self):
        self.updated += 1
        return self.root


@pytest.fixture
def shell(tmp_path, monkeypatch):
    root = tmp_path / "new"
    shutil.copytree(ROOT / "foreman", root / "foreman", ignore=shutil.ignore_patterns("__pycache__"))
    f = root / "foreman" / "__init__.py"
    f.write_text(f.read_text("utf-8").replace(__version__, "9.1.0"), "utf-8")
    f = root / "foreman" / "setup.py"                 # 换后台是另起进程，这里不能碰真实的定时任务
    f.write_text(f.read_text("utf-8").replace("def refresh_schedule() -> bool:", "def refresh_schedule() -> bool:\n    return False"), "utf-8")
    if sys.platform == "linux":                       # 同 conftest：借用 macOS 的实现；另起的进程里要再换一次
        with (root / "foreman" / "osal" / "__init__.py").open("a", encoding="utf-8") as h:
            h.write("\n\ndef current():\n    from .macos import MacOS\n    MacOS.schedule_status = lambda self: dict.fromkeys((\"poll\", \"collect\"), False)\n    return MacOS()\n")
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text('{"version": "9.1.0"}', "utf-8")
    (root / "CHANGELOG.md").write_text(LOG.format(stop=""), "utf-8")
    s = Shell(root)
    monkeypatch.setattr(agents, "get", lambda cfg: s)
    monkeypatch.setattr(upgrade, "checkup", lambda: "✅ 看板")       # 体检会真的调飞书
    assert install.sync() == "updated"
    return s


def test_upgrade_swaps_plugin_and_background(shell):
    code, text = upgrade.run(config.load())
    assert code == 0 and shell.updated == 1 and upgrade.engine() == "9.1.0"
    assert f"{__version__} → 9.1.0" in text and text.index("新功能甲") < text.index("新功能乙") and "很早的" not in text
    assert "👉 要你做\n- 点一下授权" in text and "✅ 看板" in text and "/reload-plugins" in text
    assert upgrade.run(config.load())[1].startswith("已经是最新版 9.1.0") and shell.updated == 1


def test_new_source_is_offered_to_users_of_old_versions(shell):
    """旧版的升级命令只会用新版代码跑体检，询问要从那里出来；插件自动更新的，在「已经是最新版」后面补问。"""
    config.update({"sources": {"feishu_chat": {"enabled": True}}})
    upgrade.run(config.load())
    path = [os.path.join(os.environ["SystemRoot"], "System32")] if sys.platform == "win32" else ["/usr/bin", "/bin"]
    p = upgrade._new({**install.env(), "PATH": os.pathsep.join(path)}, "doctor")      # 另起的进程里找不到 lark-cli，不会真的调飞书
    assert "👉 新增了信息源「飞书邮箱」" in p.stdout, p.stderr
    assert "飞书邮箱" in upgrade.run(config.load())[1]
    config.update({"sources": {"feishu_mail": {"enabled": False}}})
    assert "👉" not in upgrade.run(config.load())[1]


def test_check_changes_nothing(shell, capsys):
    assert cli.main(["upgrade", "--check"]) == 0
    assert "有新版" in capsys.readouterr().out and not shell.updated and upgrade.engine() == __version__


def test_irreversible_change_needs_consent(shell):
    (shell.root / "CHANGELOG.md").write_text(LOG.format(stop="- 不能退回：看板会改名\n"), "utf-8")
    code, text = upgrade.run(config.load())
    assert code == 3 and "⚠️ 升级后不能退回\n- 看板会改名" in text and not shell.updated and upgrade.engine() == __version__
    assert upgrade.run(config.load(), yes=True)[0] == 0 and upgrade.engine() == "9.1.0"


def test_busy_background_is_finished_next_time(shell):
    lock, slept = osal.current().try_lock(config.home() / "state" / "poll.lock"), []
    code, text = upgrade.run(config.load(), sleep=slept.append)
    assert code == 4 and "再说一次「升级主动助理」" in text and upgrade.engine() == __version__ and sum(slept) == upgrade.BUSY_WAIT
    lock.close()
    assert upgrade.run(config.load())[0] == 0 and upgrade.engine() == "9.1.0"


def test_offline_or_failed_update_leaves_background_alone(shell, capsys, monkeypatch):
    shell.offline = True
    assert cli.main(["upgrade"]) == 1 and "连不上 GitHub" in capsys.readouterr().err
    shell.offline = False
    old = shell.root.with_name("old")
    (old / ".claude-plugin").mkdir(parents=True)
    (old / ".claude-plugin" / "plugin.json").write_text('{"version": "0.0.1"}', "utf-8")
    monkeypatch.setattr(shell, "update_plugin", lambda: old)
    assert cli.main(["upgrade"]) == 1 and "没有更新成功" in capsys.readouterr().err and upgrade.engine() == __version__


def test_old_window_does_not_swap_back(shell):
    upgrade.run(config.load())
    assert install.sync() == "older" and upgrade.engine() == "9.1.0"
    shutil.rmtree(config.home() / "app" / install.current())
    assert install.sync() == "updated", "新版的文件没了，能用的旧版也要换上"


def test_brief_mentions_each_version_once(app, shell, monkeypatch):
    app.agent.refresh_plugin = shell.refresh_plugin
    text = lambda: str(collected(app, monkeypatch, [], []).sections)
    app.notifier.inner.ok = False
    assert "有新版 9.1.0" in text()
    app.notifier.inner.ok = True
    assert "有新版 9.1.0" in text(), "没发出去不算提过"
    assert "有新版" not in text() and shell.looked == 1, "一天只查一次"


def test_lookup_failure_does_not_hurt_brief(app, shell):
    shell.offline = True
    assert upgrade.notice(shell, NOW) == ""
    shell.offline = False
    assert upgrade.notice(shell, NOW) == "9.1.0", "没查成，同一天可以再查"
    shell.offline = True
    assert upgrade.notice(shell, NOW + timedelta(days=1)) == "9.1.0", "查不到就用上次的结果"


def test_changelog_covers_current_version():
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    heads = re.findall(r"(?m)^## (\S+)", text)
    assert heads[0] == __version__ == json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text("utf-8"))["version"]
    assert heads == sorted(heads, key=upgrade.num, reverse=True)
    old = upgrade.describe(upgrade.changes(text, "0.4.0", __version__))
    assert "不能退回" in old and "不能退回\n" not in upgrade.describe(upgrade.changes(text, "0.7.0", __version__))
