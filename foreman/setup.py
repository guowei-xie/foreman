"""安装步骤。每步都能单独重跑，已完成的会自动识别；交互由外壳（如 /foreman:setup）负责，这里只做事和报状态。"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, agents, boards, config, install, lark, notify, osal, rhythm, sources
from .boards.drive import SCOPES as DRIVE_SCOPES
from .boards.feishu import SCOPES as BOARD_SCOPES, provision
from .core import clock
from .notify.base import Note
from .sources import commands, feishu_base, feishu_sheet
from .sources.base import Ctx
from .sources.feishu_mail import FeishuMail
from .sources.tables import TableSource, need
from .util import redact

STEPS = {"env": "检查运行环境", "consent": "同意读取范围", "profile": "岗位和职责", "sources": "选择信息源", "lark": "飞书授权",
         "board": "建看板", "notify": "通知机器人", "brief": "简报和节奏", "repos": "代码仓库（可选）", "schedule": "定时运行"}
DOC_SCOPES = ("docx:document:create", "docx:document:write_only", "docx:document:readonly")


def scopes(cfg: dict) -> list[str]:
    """看板必需 + 存产物 + 新建云文档 + 所选来源需要的。"""
    out = [*BOARD_SCOPES, *DRIVE_SCOPES, *DOC_SCOPES]
    for s in sources.enabled(cfg):
        out += s.scopes
    return list(dict.fromkeys(out))


def check_env(cfg: dict) -> dict:
    out = {"python": {"ok": sys.version_info >= (3, 10), "info": sys.version.split()[0]}}
    try:
        out["agent"] = {"ok": True, "info": agents.get(cfg).check()}
    except Exception as e:
        out["agent"] = {"ok": False, "info": str(e)[:200]}
    out["lark-cli"] = {"ok": bool(shutil.which("lark-cli")), "info": shutil.which("lark-cli") or "没装：npm install -g @larksuite/cli"}
    return {**out, **osal.current().checks()}


def check_lark(cfg: dict) -> dict:
    if not shutil.which("lark-cli"):
        return {"ok": False, "need": "install", "info": "还没装 lark-cli"}
    st = lark.call(["auth", "status", "--json", "--verify"], retries=1, timeout=60, as_user=False)
    text = json.dumps(st, ensure_ascii=False)
    if "not configured" in text or "config init" in text:
        return {"ok": False, "need": "config", "info": "还没有配置飞书应用"}
    r = lark.call(["auth", "check", "--scope", " ".join(scopes(cfg)), "--json"], retries=1, timeout=60, as_user=False)
    d = r.get("data") if isinstance(r.get("data"), dict) else r
    miss = d.get("missing") or []
    if d.get("ok") is True and not miss:
        return {"ok": True, "info": "授权齐全"}
    if not miss:
        return {"ok": False, "need": "login", "info": str((r.get("error") or {}).get("message") or r)[:300], "missing": scopes(cfg)}
    return {"ok": False, "need": "login", "info": f"还缺 {len(miss)} 项权限", "missing": miss}


def status(deep: bool = True) -> dict:
    """每步：done / todo / optional。"""
    raw, cfg = config.raw(), config.load()
    env = check_env(cfg)
    lk = check_lark(cfg) if deep else {"ok": None}
    s = {"env": all(v["ok"] for v in env.values()), "consent": bool(cfg["consent"]), "profile": bool(cfg["profile"]["role"]),
         "sources": bool(raw.get("sources")), "lark": lk["ok"], "board": bool(cfg["board"].get("url")),
         "notify": bool(config.secrets().get("feishu_webhook")), "brief": "brief" in raw or "rhythm" in raw, "repos": bool(cfg["repos"]) or raw.get("repos") == [],
         "schedule": all(osal.current().schedule_status().values())}
    todo = [k for k in STEPS if not s[k]]
    return {"home": str(config.home()), "steps": [{"step": k, "title": t, "done": s[k]} for k, t in STEPS.items()], "next": todo[0] if todo else None,
            "env": env, "lark": lk}


def recommend(role: str) -> dict[str, bool]:
    """按岗位给信息源的推荐勾选。"""
    dev = bool(re.search(r"开发|工程|技术|研发|数据|算法|测试|运维|dev|engineer", role, re.I))
    return {s.name: s.default if s.name != "local_repos" else dev for s in sources.BUILTIN}


def list_sources(cfg: dict) -> list[dict]:
    on, rec = {s.name for s in sources.enabled(cfg)}, recommend(cfg["profile"]["role"])
    return [{"name": s.name, "title": s.title, "desc": s.desc, "enabled": s.name in on, "recommended": rec[s.name],
             "needs": list(s.needs), "scopes": list(s.scopes), **({"ask": s.ask} if s.ask else {})} for s in sources.BUILTIN]


def offers() -> str:
    """新增的、还没问过用户要不要开的来源。写进体检输出：升级命令会用新版代码跑一次体检，从旧版升上来的也能看到。

    配置里写过开关（不管开还是关）就算问过；还没选过来源的新用户由安装向导来问。"""
    have = config.raw().get("sources") or {}
    todo = [s for s in sources.BUILTIN if s.ask and have and "enabled" not in (have.get(s.name) or {})]
    cmd = lambda s, on: f"foreman config '{json.dumps({'sources': {s.name: {'enabled': on}}})}' --apply"
    return "\n\n".join(f"👉 新增了信息源「{s.title}」，请用选择题问用户一次，默认不打开：{s.ask}。\n"
                       f"- 用户选打开：运行 {cmd(s, True)}；再运行 foreman setup status，lark.missing 非空就带用户补授权；最后运行 foreman doctor 确认能读\n"
                       f"- 用户选不要：运行 {cmd(s, False)}，以后不再问" for s in todo)


def set_sources(names: list[str]) -> dict:
    known = {s.name: s for s in sources.BUILTIN}
    bad = [n for n in names if n not in known]
    if bad:
        raise ValueError(f"没有这些信息源：{bad}；可选：{list(known)}")
    for n in names:
        lack = [d for d in known[n].needs if d not in names]
        if lack:
            raise ValueError(f"「{known[n].title}」要和「{'、'.join(known[d].title for d in lack)}」一起开")
    for n in names:
        if isinstance(known[n], TableSource) and not tables(config.load(), n):
            raise ValueError(f"「{known[n].title}」要先指定读哪张：foreman setup table <表格链接>")
    if "commands" in names and not (config.load()["sources"].get("commands") or {}).get("items"):
        raise ValueError("「自定义命令」要先登记：foreman setup command <名称> --note <说明> -- <命令…>")
    return config.update({"sources": {n: {"enabled": n in names} for n in known}})


def tables(cfg: dict, source: str) -> list[dict]:
    return (cfg["sources"].get(source) or {}).get("tables") or []


def add_table(url: str) -> list[dict]:
    """登记一张要读的多维表格或电子表格，并打开对应的来源。同一个读取范围重复登记，只更新。返回登记过的全部表格。"""
    m = re.match(r"https://[\w.-]+\.(?:feishu\.cn|larksuite\.com|larkoffice\.com)/(wiki|base|sheets)/(\w+)", url)
    if not m:
        raise ValueError("这不像飞书表格的链接，路径应该是 /base/…（多维表格）、/sheets/…（电子表格）或 /wiki/…（知识库里的表格）")
    kind = {"base": "bitable", "sheets": "sheet"}.get(m[1]) or need(["wiki", "+node-get", "--node-token", m[2]], "查看链接类型").get("obj_type")
    mod = {"bitable": feishu_base, "sheet": feishu_sheet}.get(kind)
    if not mod:
        raise ValueError(f"这个链接不是多维表格或电子表格（类型是 {kind}）")
    cfg, name, t = config.load(), mod.__name__.rsplit(".", 1)[-1], mod.resolve(url)
    if t.get("table_id") and t["table_id"] == cfg["board"].get("table_id"):
        raise ValueError("这是主动助理自己的看板，它本来就会读，不用再接入")
    where = lambda x: {k: v for k, v in x.items() if k in ("table_id", "view_id", "token", "sheet_id")}
    new = config.update({"sources": {name: {"enabled": True, "tables": [*(x for x in tables(cfg, name) if where(x) != where(t)), t]}}})
    return [x for s in sources.BUILTIN if isinstance(s, TableSource) for x in tables(new, s.name)]


def add_command(name: str, argv: list[str], note: str = "") -> str:
    """登记一条采集时运行的只读命令，并打开对应的来源。先真的跑一次，跑不通就不登记。同名的更新。返回这次输出的开头。"""
    if not name.strip() or not argv:
        raise ValueError("要写名称和命令")
    exe = shutil.which(argv[0])                       # 存绝对路径：定时任务里的 PATH 和终端里的不一定一样
    if not exe:
        raise ValueError(f"找不到这个命令：{argv[0]}")
    cmd = [str(Path(exe).absolute()), *argv[1:]]
    text = commands.run(cmd)
    items = (config.load()["sources"].get("commands") or {}).get("items") or []
    new, at = {"name": name, "command": cmd, "note": note}, next((i for i, x in enumerate(items) if x["name"] == name), len(items))
    config.update({"sources": {"commands": {"enabled": True, "items": [*items[:at], new, *items[at + 1:]]}}})
    return redact(text)[:500] or "（没有输出）"


def consent() -> None:
    config.update({"consent": f"{datetime.now():%Y-%m-%d %H:%M}"})


def board(name: str = "主动助理") -> dict:
    return provision(name, config.load()["board"], lambda b: config.update({"board": b}))


def set_webhook(url: str, secret: str = "") -> None:
    if not re.fullmatch(r"https://open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/v2/hook/[\w-]+", url):
        raise ValueError("这不像飞书群机器人的地址，应以 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头")
    config.set_secret("feishu_webhook", url)
    config.set_secret("feishu_webhook_secret", secret)


def test_notify() -> bool:
    cfg = config.load()
    b = boards.get(cfg) if cfg["board"].get("url") else None
    return notify.get(cfg, b).send(Note(title="👋 主动助理已接通", body="以后每日简报、待你审核的方案和交付结果都会发到这里。", kind="done"))


def add_repo(path: str, name: str = "", base: str = "", test: list[str] | None = None, test_dir: str = "") -> dict:
    from .sources.base import git
    p = Path(path).expanduser().resolve()
    if git(str(p), "rev-parse", "--is-inside-work-tree").strip() != "true":
        raise ValueError(f"不是 git 仓库：{p}")
    base = base or git(str(p), "branch", "--show-current").strip()
    if git(str(p), "rev-parse", "--verify", "--quiet", base).startswith("（失败"):
        raise ValueError(f"仓库里没有这个分支：{base}")
    item = {"name": name or p.name, "path": str(p), "base": base, "test": test or [], "test_dir": test_dir}
    return config.update({"repos": [r for r in config.load()["repos"] if r["path"] != str(p)] + [item]})


def schedule() -> dict:
    cfg = config.load()
    lack = [k for k, ok in (("看板", cfg["board"].get("url")), ("读取同意", cfg["consent"])) if not ok]
    if lack:
        raise RuntimeError(f"先完成：{'、'.join(lack)}")
    if install.current() == "":
        raise RuntimeError("引擎还没安装到本机，请通过插件命令运行一次")
    clock.reset()                                     # 从现在算起，今天已经过去的时间点不补
    osal.current().schedule(jobs())
    return osal.current().schedule_status()


def jobs() -> dict[str, list[str]]:
    return {"poll": [*install.launcher(), "poll", "--due"], "collect": [*install.launcher(), "collect", "--due"]}


def refresh_schedule() -> bool:
    """引擎升级后，已经在跑的定时任务如果还是旧的登记方式，就重新登记。"""
    o = osal.current()
    if not any(o.schedule_status().values()) or o.schedule_current(jobs()):
        return False
    schedule()
    return True


def doctor() -> list[tuple[bool, str, str]]:
    """逐项体检：(是否正常, 项目, 说明)。"""
    cfg, out = config.load(), []

    def add(name, fn):
        try:
            r = fn()
            out.append((r[0], name, r[1]) if isinstance(r, tuple) else (True, name, str(r or "正常")))
        except Exception as e:
            out.append((False, name, str(e)[:200]))
    out.append((True, "版本", __version__))
    for k, v in check_env(cfg).items():
        out.append((v["ok"], k, v["info"]))
    lk = check_lark(cfg)
    out.append((bool(lk["ok"]), "飞书授权", lk["info"]))
    add("看板", lambda: f"能读，{len(boards.get(cfg).read())} 张卡片")
    add("通知", lambda: (bool(config.secrets().get("feishu_webhook")), "已配置（不发测试消息）" if config.secrets().get("feishu_webhook") else "没有配置机器人"))
    add("配置", lambda: config.validate(cfg))
    if any(s.name == "feishu_mail" for s in sources.enabled(cfg)):
        add("飞书邮箱", lambda: FeishuMail().check(Ctx(datetime.now(), datetime.now(), config.home(), cfg, {}, None, deadline=time.monotonic() + 60)))
    for r in cfg["repos"]:
        add(f"仓库 {r['name']}", lambda r=r: ((Path(r["path"]) / ".git").exists(), r["path"]))
    st = osal.current().schedule_status()
    out.append((all(st.values()), "定时任务", "，".join(f"{k} {'已启动' if v else '没启动'}" for k, v in st.items())))
    if all(st.values()):
        add("到点检查", clock.health)
    for line in rhythm.describe(cfg, n=3):
        out.append((True, "节奏", line))
    c = config.read_json(config.home() / "state" / "collect.json", {})
    out.append((True, "上次采集", c.get("last_ok", "还没有跑过")))
    log = config.home() / "state" / "foreman.log"
    if log.exists():
        lines = log.read_text("utf-8", errors="replace").splitlines()[-500:]
        den = [l for l in lines if "权限拒绝" in l]
        out.append((True, "被拒绝的操作", f"近期 {len(den)} 次" + (f"，最近：{den[-1][:160]}" if den else "")))
    return out
