"""权限、配置、安装步骤、迁移、隐私检查。"""
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from foreman import cli, config, install, lark, legacy, setup
from foreman.agents.claude import Claude
from foreman.boards import feishu
from foreman.core import perms, results
from foreman.sources.local import enc
from foreman.util import clip, redact, tidy

ROOT = Path(__file__).resolve().parent.parent


# ---- 权限
def test_plan_has_no_write_or_code_execution():
    t = Claude.tools(perms.plan_caps(config.load()))
    assert not [x for x in t if x.startswith(("Write", "Edit", "Bash(python", "Bash(docker", "Bash(lark-cli:"))]
    assert not [x for x in t if any(k in x for k in ("+messages-send", "+create", "+update", "push", "merge"))]


def test_exec_writes_only_own_dirs(tmp_path):
    cfg = {**config.load(), "repos": [{"name": "app", "path": str(tmp_path / "app"), "base": "main", "test": ["pytest"]}]}
    doc = Claude.tools(perms.exec_caps(cfg, "r1", tmp_path / "w", False, ["TOK"]))
    code = Claude.tools(perms.exec_caps(cfg, "r1", tmp_path / "w", True, []))
    w = lambda ts: [x for x in ts if x.startswith("Write")]
    root = tmp_path.as_posix()
    root = f"//{root[0].lower()}{root[2:]}" if root[1] == ":" else f"/{root}"
    assert w(doc) == [f"Write({root}/w/**)"] and w(code)[1] == f"Write({root}/app-foreman-r1/**)"
    assert "Bash(lark-cli docs +update --doc TOK:*)" in doc and not [x for x in code if "+update" in x]


def test_cmd_isolated_from_user_settings():
    a = Claude(config.load())
    a.binary = lambda: "claude"
    c = a.cmd(perms.plan_caps(config.load()), session="new")
    assert c[c.index("--setting-sources") + 1] == "project" and c[c.index("--permission-mode") + 1] == "dontAsk"
    assert c[c.index("--tools") + 1] == "Read,Glob,Grep,WebSearch,Bash" and c[c.index("--session-id") + 1] == "new"
    f = a.cmd(perms.plan_caps(config.load()), session="new", resume="old")
    assert f[f.index("--resume") + 1] == "old" and "--fork-session" in f
    assert "--fork-session" not in a.cmd(perms.plan_caps(config.load()), session="old", resume="old")


def test_test_command_only_runs_in_own_worktree(tmp_path):
    cfg = {"repos": [{"name": "app", "path": str(tmp_path / "app"), "base": "main", "test": ["touch", "ran"]}]}
    for d in ("app", "app-foreman-r1", "app-other"):
        (tmp_path / d).mkdir()
    assert perms.run_test(cfg, str(tmp_path / "app"), []) == 2 and perms.run_test(cfg, str(tmp_path / "app-other"), []) == 2
    assert perms.run_test(cfg, str(tmp_path / "app-foreman-r1"), []) == 0 and (tmp_path / "app-foreman-r1" / "ran").exists()


def test_parse_stream_takes_main_session_only():
    ev = [{"type": "assistant", "message": {"id": "1", "content": [{"type": "text", "text": "甲"}]}},
          {"type": "assistant", "parent_tool_use_id": "t", "message": {"id": "2", "content": [{"type": "text", "text": "子任务"}]}},
          {"type": "assistant", "message": {"id": "3", "content": [{"type": "tool_use", "id": "u", "input": {"command": "lark-cli docs +create"}}]}},
          {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "u", "content": "ok"}]}},
          {"type": "result", "session_id": "s", "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "git push"}}]}]
    r = Claude.parse("\n".join(map(json.dumps, ev)), "", 0)
    assert r.texts == ["甲"] and r.denials == ["Bash 'git push'"] and r.commands == [("lark-cli docs +create", '"ok"')]


def test_pick_needs_complete_format():
    assert results.pick(["===DELIVERY===\n===FACTS===\n- x"], "exec") is None
    assert results.pick(["===JSON===\n{\"a\":1}\n===END===", "完成"], "json") == '{"a":1}'


# ---- 配置与安装
@pytest.mark.parametrize("bad", [{"brief": {"sections": ["新建议"]}}, {"rhythm": {"briefs": [{"name": "早报", "at": ["25:00"]}]}}, {"brief": {"detail": "超长"}},
                                 {"rhythm": {"briefs": [{"name": "早报", "at": ["08:00"], "weekdays": [0]}]}}, {"repos": [{"name": "x", "path": "rel", "base": "main"}]}])
def test_bad_config_is_rejected_and_not_saved(bad):
    with pytest.raises(ValueError):
        config.update(bad)
    assert config.raw() == {}


def test_config_keeps_defaults_and_secrets_private():
    config.update({"brief": {"max_new": 3}})
    assert config.load()["brief"]["detail"] == "标准" and config.raw() == {"brief": {"max_new": 3}}
    config.set_secret("k", "v")
    if sys.platform != "win32":                       # Windows 没有这组权限位，靠用户目录本身只有本人能读
        assert (config.home() / "secrets.json").stat().st_mode & 0o077 == 0


def test_sources_follow_role_and_dependencies():
    assert setup.recommend("后端开发")["local_repos"] and not setup.recommend("产品经理")["local_repos"]
    with pytest.raises(ValueError, match="一起开"):
        setup.set_sources(["feishu_files"])
    cfg = setup.set_sources(["feishu_agenda"])
    s = setup.scopes(cfg)
    assert "calendar:calendar:readonly" in s and "search:message" not in s, "只申请所选来源需要的权限"


def test_provision_resumes_after_interruption(monkeypatch):
    calls, broken = [], [True]
    views = [{"name": "表格", "id": "v0"}]

    def call(args, **k):
        calls.append(args[1] if args[0] == "base" else "create-base")
        if calls[-1] == "+table-create" and broken.pop():
            return {"ok": False, "error": "断网"}
        if calls[-1] == "+view-create":
            views.append({"name": json.loads(args[-1])["name"], "id": f"v{len(views)}"})
        return {"ok": True, "data": {"create-base": {"base": {"base_token": "B", "url": "https://example.com/base/B"}},
                                     "+table-create": {"table": {"id": "T"}}, "+view-list": {"views": list(views)}}.get(calls[-1], {})}
    monkeypatch.setattr(lark, "call", call)
    with pytest.raises(RuntimeError):
        setup.board()
    broken.append(False)
    b = setup.board()
    assert calls.count("create-base") == 1 and b["url"] == "https://example.com/base/B?table=T&view=v1"
    n = calls.count("+view-create")
    setup.board()
    assert calls.count("+table-create") == 2 and calls.count("+view-create") == n


def test_choosing_defaults_marks_step_done(monkeypatch, capsys):
    monkeypatch.setattr(setup, "check_env", lambda c: {})
    done = lambda: {s["step"]: s["done"] for s in setup.status(deep=False)["steps"]}
    assert not done()["brief"] and not done()["repos"]
    cli.main(["config", '{"brief": {"detail": "标准"}, "repos": []}'])
    assert not done()["brief"], "预览不保存"
    cli.main(["config", '{"brief": {"detail": "标准"}, "repos": []}', "--apply"])
    assert done()["brief"] and done()["repos"]


def test_register_repo_with_test_command(tmp_path, capsys):
    r = tmp_path / "app"
    for c in (["init", "-q", "-b", "main", str(r)], ["-C", str(r), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *c], check=True)
    assert cli.main(["setup", "repo", str(r), "--base", "main", "--", "python3", "-m", "pytest", "-q"]) == 0
    assert config.load()["repos"][0]["test"] == ["python3", "-m", "pytest", "-q"]
    assert cli.main(["setup", "repo", str(r), "--base", "nope"]) == 2 and cli.main(["setup", "repo", str(tmp_path)]) == 2


def test_schedule_requires_consent_and_board():
    with pytest.raises(RuntimeError, match="看板、读取同意"):
        setup.schedule()


def test_engine_installs_and_launcher_works():
    assert install.sync() == "updated" and install.sync() == "same"
    r = subprocess.run([*install.launcher(), "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and (r.stdout.strip() or sys.platform == "win32")      # pythonw 没有输出，内容在 test_windows 里查


def test_engine_not_swapped_while_cards_run():
    from foreman import osal
    lock = osal.current().try_lock(config.home() / "state" / "poll.lock")
    assert install.sync() == "busy" and install.current() == ""
    lock.close()
    assert install.sync() == "updated"


# ---- 迁移
@pytest.fixture
def old(tmp_path):
    o = tmp_path / "old"
    config.write_json(o / "config.json", {"base_token": "B", "table_id": "T", "board_url": "https://example.com/b?table=T", "ignore_rules": ["审批"],
                                          "chat_blacklist": ["大群"], "project_dir": "p", "claude_timeout": 900})
    config.write_json(o / "state" / "sessions.json", {"r1": {"session": "s1", "phase": "done", "cost": 1}})
    config.write_json(o / "state" / "collect.json", {"last_end": "2026-01-15T08:30:00"})
    config.write_json(o / "state" / "global.json", {"cards": {"r1": {"结论": "x"}}})
    config.write_json(o / "hook.json", {"webhook_url": "https://example.com/hook"})
    (o / "p" / "r1").mkdir(parents=True)
    return o


def test_legacy_preview_writes_nothing(old):
    before = sorted(p for p in old.rglob("*"))
    text = legacy.summary(legacy.plan(old, old / "hook.json"))
    assert "卡片会话 1 个" in text and "⚠️" not in text and not config.home().exists() and sorted(old.rglob("*")) == before


def test_legacy_apply_keeps_old_dirs(old, monkeypatch, app):
    monkeypatch.setattr(feishu.FeishuBoard, "ensure_options", lambda self: [])
    bak = legacy.apply(legacy.plan(old, old / "hook.json"))
    st = app.state("r1")
    assert st["session"] == "s1" and app.work("r1", st) == old.resolve() / "p" / "r1" and app.cwd(st) == old.resolve() / "p" and bak.is_dir()
    assert config.load()["sources"]["agent_sessions"]["skip"] == [enc(old.resolve())]
    assert config.load()["timeout"] == 900 and config.secrets()["feishu_webhook"] == "https://example.com/hook"


def test_legacy_refuses_with_pending_instruction(old):
    config.write_json(old / "state" / "sessions.json", {"r1": {"session": "s1", "pending": {"kind": "exec"}}})
    with pytest.raises(RuntimeError, match="先等它结束"):
        legacy.apply(legacy.plan(old))


# ---- 脱敏与隐私
def test_redact_and_tidy():
    s = redact("password=hunter22 Authorization: Bearer abcdefghijklmnop https://open.feishu.cn/open-apis/bot/v2/hook/" + "a" * 12)
    assert "hunter22" not in s and "abcdefghijklmnop" not in s and "a" * 12 not in s
    assert tidy("见 /tmp/x/y.md，https://example.com/a") == "见 本地文件，[链接](https://example.com/a)"
    assert clip("第一句。第二句很长很长", 7) == "第一句。"


def test_private_scan_catches_leaks():
    m = runpy.run_path(str(ROOT / "scripts" / "check_private.py"))
    rs = {k: v for k, v in m["rules"]().items() if k != "本机词表"}
    bad = ["/Us" "ers/alice/x", "ou_" + "0a" * 12, "https://acme.fei" "shu.cn/base", "git.co" "rp.example.com", "sk-" + "a" * 24, "a@acme" ".com", "138" + "00001111"]
    assert all(m["scan"](b, "f", rs) for b in bad)
    assert not m["scan"]("~/.foreman https://open.feishu.cn 'https://example.com'", "f", rs)
    assert "alice" not in str(m["scan"](bad[0], "f", rs)), "报告不回显原文"


REAL_CALL = lark.call


def test_rate_limit_backs_off_and_gives_up(monkeypatch):
    import types
    replies, waits, clock = [99991400, 99991400, 0], [], [0.0]

    def run(*a, **k):
        code = replies.pop(0)
        return types.SimpleNamespace(stdout=json.dumps({"ok": True} if not code else {"ok": False, "error": {"code": code}}), stderr="")

    def sleep(s):
        waits.append(s)
        clock[0] += s
    monkeypatch.setattr(lark, "subprocess", types.SimpleNamespace(run=run, TimeoutExpired=TimeoutError))
    monkeypatch.setattr(lark, "time", types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    assert REAL_CALL(["x"])["ok"] and waits == [15, 30]
    replies += [99991400] * 20
    out = REAL_CALL(["x"], timeout=200, retries=3)
    assert not out["ok"] and out["transient"] and sum(waits) == 45 + 45
