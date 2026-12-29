"""命令行入口。加 --json 的命令给各 Agent 的外壳用，输出稳定可解析。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, config, rhythm


def out(x) -> None:
    print(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1))


def _app():
    from .core.app import App
    return App()


def _diff(old: dict, new: dict, pre: str = "") -> list[str]:
    rows = []
    for k in dict.fromkeys([*old, *new]):
        a, b = old.get(k), new.get(k)
        if isinstance(a, dict) and isinstance(b, dict):
            rows += _diff(a, b, f"{pre}{k}.")
        elif a != b:
            rows.append(f"{pre}{k}：{json.dumps(a, ensure_ascii=False)} → {json.dumps(b, ensure_ascii=False)}")
    return rows


def cmd_config(a) -> int:
    if not a.patch:
        out(config.load())
        return 0
    patch = json.loads(sys.stdin.read() if a.patch == "-" else a.patch)
    unknown = [k for k in patch if k not in config.DEFAULTS]
    if unknown:
        raise ValueError(f"没有这些配置项：{unknown}")
    old, new = config.load(), config._merge(config.load(), patch)
    config.validate(new)
    rows = _diff(old, new)
    print("\n".join(rows) or "没有变化")
    if any(r.startswith(("rhythm", "poll_seconds")) for r in rows):
        print("\n改完之后：\n" + "\n".join(f"- {x}" for x in rhythm.describe(new)) + "\n")
    if a.apply:                                       # 没有差异也保存：向导靠它知道「就用默认」已经选过
        config.update(patch)
        print("已保存")
        if new["rhythm"] != old["rhythm"]:
            from .core import clock
            clock.reset()                             # 新规则从现在算起，今天已经过去的时间点不补
            from . import osal
            on = all(osal.current().schedule_status().values())
            print("新节奏已生效，不用重新注册定时任务" if on else "注意：定时任务还没启动，现在不会自动运行；装完其余步骤后运行 foreman setup schedule")
    elif rows:
        print("（只是预览，加 --apply 才保存）")
    return 0


def cmd_brief(a) -> int:
    from .core import brief, collect
    if a.sample:
        class B:                                      # 样例不需要真看板
            url = staticmethod(lambda c=None: "https://example.com")

        class A:
            cfg, board = config.load(), B
        out(brief.as_text(brief.build(A, brief.SAMPLE)))
        return 0
    app = _app()
    since = datetime.fromisoformat(a.since) if a.since else None
    entry = next((b for b in app.cfg["rhythm"]["briefs"] if b["name"] == a.name), None)
    if a.name and not entry:
        raise ValueError(f"没有叫「{a.name}」的简报；现有：{[b['name'] for b in app.cfg['rhythm']['briefs']]}")
    if a.push:
        return 0 if collect.run(app, since, entry=entry) else 1
    if entry and entry.get("kind") == "recap":
        from .core import recap
        note = recap.once(app, entry, dry=True)
    else:
        note = collect.once(app, dry=True, since=since, material=Path(a.material) if a.material else None, entry=entry)
    out(brief.as_text(note) + "\n\n（预览：没有写看板，也没有推送）")
    return 0


def cmd_setup(a) -> int:
    from . import setup
    if a.step == "status":
        out(setup.status())
    elif a.step == "consent":
        setup.consent()
        out("已记录")
    elif a.step == "sources":
        if a.values:
            setup.set_sources(a.values)
        out(setup.list_sources(config.load()))
    elif a.step == "scopes":
        out(" ".join(setup.scopes(config.load())))
    elif a.step == "board":
        out({"url": setup.board(*(a.values[:1]))["url"]})
    elif a.step == "notify":                          # 地址从标准输入读，不出现在命令行和进程列表里
        parts = sys.stdin.read().split()
        if parts:
            setup.set_webhook(*parts[:2])
        ok = setup.test_notify()
        out("测试通知已发出" if ok else "发送失败，看 state/foreman.log")
        return 0 if ok else 1
    elif a.step == "repo":
        if len(a.values) != 1:
            raise ValueError("用法：foreman setup repo <仓库绝对路径> [--base 分支] [--test-dir 子目录] [-- 测试命令…]")
        out(setup.add_repo(a.values[0], a.name, a.base, a.after, a.test_dir)["repos"])
    elif a.step == "table":
        if len(a.values) != 1:
            raise ValueError("用法：foreman setup table <多维表格或电子表格链接>")
        out([{"name": t["name"], "url": t["url"]} for t in setup.add_table(a.values[0])])
    elif a.step == "command":
        if len(a.values) != 1 or not a.after:
            raise ValueError("用法：foreman setup command <名称> [--note 说明] -- <命令…>")
        out(f"已登记「{a.values[0]}」，这次的输出开头：\n{setup.add_command(a.values[0], a.after, a.note)}")
    elif a.step == "schedule":
        out(setup.schedule())
    elif a.step == "unschedule":
        from . import osal
        osal.current().unschedule()
        out("定时任务已停")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="foreman", description="主动助理 foreman")
    p.add_argument("--version", action="version", version=__version__)
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("poll", help="推进看板上的卡片（定时任务调用）")
    c.add_argument("--due", action="store_true", help="到了设定的间隔、且不在免打扰时段才运行")
    c = s.add_parser("collect", help="采集并推送简报（定时任务调用）")
    c.add_argument("--since")
    c.add_argument("--due", action="store_true", help="只出到点的简报")
    s.add_parser("overview", help="现在的设置、节奏和近期使用情况（改设置前先看）")
    c = s.add_parser("brief", help="立即生成简报，默认只预览")
    c.add_argument("name", nargs="?", default="", help="节奏里的哪一份，不填用通用设置")
    c.add_argument("--push", action="store_true", help="写看板并推送")
    c.add_argument("--since", help="从什么时候开始取，如 2026-01-15T00:00")
    c.add_argument("--material", help="用已有的材料目录重新提炼，不重新采集")
    c.add_argument("--sample", action="store_true", help="用内置样例看排版")
    s.add_parser("review", help="立即做一次调度盘点")
    c = s.add_parser("learn", help="从你的选择里学到的偏好：不带参数是查看")
    c.add_argument("--preview", action="store_true", help="现在就总结一次，只看不写")
    c.add_argument("--drop", metavar="编号", help="删掉一条，如 p1")
    c = s.add_parser("situation", help="近期情况：不带参数是查看，到期自动失效")
    c.add_argument("--add", metavar="内容", help="记下一条")
    c.add_argument("--until", metavar="日期", default="", help="最后一天有效的日期，如 2026-01-15；不填是 3 天后")
    c.add_argument("--drop", metavar="编号", help="删掉一条，如 s1")
    c = s.add_parser("cards", help="列出卡片会话")
    c.add_argument("--all", action="store_true", help="包括已搁置、已归档的")
    c.add_argument("--json", action="store_true")
    c = s.add_parser("take", help="人工接管一张卡")
    c.add_argument("card")
    c.add_argument("--stop", action="store_true", help="正在运行就先停下")
    c.add_argument("--where", choices=["terminal", "desktop"])
    c.add_argument("--no-open", action="store_true")
    c = s.add_parser("cancel", help="取消误点的接管，卡片恢复原状")
    c.add_argument("card")
    c = s.add_parser("open", help="打开卡片的产物，或在看板里打开这张卡")
    c.add_argument("card")
    c.add_argument("what", choices=["product", "board"])
    c = s.add_parser("handback", help="把接管的卡交还给后台")
    c.add_argument("mode", choices=["done", "continue", "replan"])
    c.add_argument("card", nargs="?", help="不填就用 --session 找")
    c.add_argument("--session", default="")
    c.add_argument("--note", default="")
    c = s.add_parser("config", help="查看或修改配置")
    c.add_argument("patch", nargs="?", help="要改的部分（JSON），- 表示从标准输入读")
    c.add_argument("--apply", action="store_true")
    c = s.add_parser("setup", help="安装步骤")
    c.add_argument("step", choices=["status", "consent", "sources", "scopes", "board", "notify", "repo", "table", "command", "schedule", "unschedule"])
    c.add_argument("values", nargs="*")
    c.add_argument("--name", default="")
    c.add_argument("--base", default="")
    c.add_argument("--test-dir", default="")
    c.add_argument("--note", default="")
    s.add_parser("doctor", help="体检")
    c = s.add_parser("upgrade", help="升级到最新版：更新插件，再把后台换成新版")
    c.add_argument("--check", action="store_true", help="只看现在的版本和有没有新版")
    c.add_argument("--yes", action="store_true", help="用户已经同意不能退回的变化")
    c = s.add_parser("import-legacy", help="从早期单人版迁移，默认只预演")
    c.add_argument("path")
    c.add_argument("--webhook-file")
    c.add_argument("--apply", action="store_true")
    s.add_parser("sync", help=argparse.SUPPRESS)
    c = s.add_parser("test", help="在卡片自己的 worktree 里跑登记过的测试")
    c.add_argument("worktree")
    c.add_argument("extra", nargs=argparse.REMAINDER)
    argv, after = list(sys.argv[1:] if argv is None else argv), []
    if argv[:1] == ["setup"] and "--" in argv:        # -- 之后原样当作要登记的命令，里面的 -m 之类不归我们解析
        i = argv.index("--")
        argv, after = argv[:i], argv[i + 1:]
    a = p.parse_args(argv)
    a.after = after
    from .core.takeover import Refused
    try:
        return _run(a)
    except (Refused, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"失败：{e}", file=sys.stderr)
        return 1


def _run(a) -> int:
    from .core import clock, collect, flow, ledger, perms, takeover
    if a.cmd == "poll":
        if not a.due or clock.poll_due(config.load()):
            flow.poll(_app())
    elif a.cmd == "collect" and a.due:
        collect.run_due(_app())
    elif a.cmd == "overview":
        from .core import usage
        out(usage.overview(_app()))
    elif a.cmd == "collect":
        return 0 if collect.run(_app(), datetime.fromisoformat(a.since) if a.since else None) else 1
    elif a.cmd == "brief":
        return cmd_brief(a)
    elif a.cmd == "review":
        out(ledger.review(_app()))
    elif a.cmd == "learn":
        from .core import learn
        if a.drop:
            out(f"已删掉：{learn.drop(_app(), a.drop)}")
        else:
            out(learn.preview(_app()) if a.preview else learn.load()["items"] or "还没有学到偏好")
    elif a.cmd == "situation":
        from .core import situation
        if a.add:
            x = situation.add(_app(), a.add, a.until)
            out(f"已记下 {x['id']}：{x['内容']}（到 {x['截止']}）")
        elif a.drop:
            out(f"已删掉：{situation.drop(_app(), a.drop)}")
        else:
            out(situation.active() or "现在没有记下近期情况")
    elif a.cmd == "cards":
        rows = takeover.listing(_app(), a.all)
        if a.json:
            out(rows)
        else:
            for i, r in enumerate(rows, 1):
                flag = "后台运行中" if r["正在运行"] else "人工接管中" if r["接管中"] else r["进度"] or ""
                print(f"{i}. {r['标题']}\n   {r['泳道']} · {flag} · 最近活动 {r['最近活动']}" + (f" · 正在{r['打开于']}打开" if r["打开于"] else "") + f" · {r['id']}")
            if not rows:
                print("还没有产生过卡片会话")
    elif a.cmd == "take":
        out(takeover.take(_app(), a.card, stop=a.stop, where=a.where, open_=not a.no_open))
    elif a.cmd == "cancel":
        out(takeover.cancel(_app(), a.card))
    elif a.cmd == "open":
        out(takeover.show(_app(), a.card, a.what))
    elif a.cmd == "handback":
        app = _app()
        cid = a.card or takeover.find(app, a.session)
        if not cid:
            raise takeover.Refused("当前会话不是卡片会话，请指明要交还哪张卡（foreman cards 可以查）")
        out(takeover.give_back(app, cid, a.mode, a.note))
    elif a.cmd == "config":
        return cmd_config(a)
    elif a.cmd == "setup":
        return cmd_setup(a)
    elif a.cmd == "doctor":
        from . import setup
        rows = setup.doctor()
        for ok, n, info in rows:
            print(f"{'✅' if ok else '❌'} {n}：{info}")
        if more := setup.offers():
            print("\n" + more)
        return 0 if all(ok for ok, _, _ in rows) else 1
    elif a.cmd == "upgrade":
        from . import upgrade
        code, text = upgrade.run(config.load(), check=a.check, yes=a.yes)
        out(text)
        return code
    elif a.cmd == "import-legacy":
        from . import legacy
        pl = legacy.plan(Path(a.path), Path(a.webhook_file) if a.webhook_file else None)
        out(legacy.summary(pl))
        out(f"已导入，备份在 {legacy.apply(pl)}" if a.apply else "\n（只是预演，什么都没写；加 --apply 才执行）")
    elif a.cmd == "sync":
        from . import install
        r = install.sync()
        if r == "busy":
            print("后台正在干活，引擎这次先不升级", file=sys.stderr)
        elif r == "updated":
            from . import setup
            if setup.refresh_schedule():
                print("定时任务已换成新的登记方式", file=sys.stderr)
    elif a.cmd == "test":
        return perms.run_test(config.load(), a.worktree, a.extra)
    return 0
