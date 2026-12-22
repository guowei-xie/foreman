"""从早期的单人版脚本迁移：配置、卡片会话、台账、提醒记录。沿用原看板，不移动任何文件。"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from . import config, sources
from .boards.feishu import FeishuBoard
from .sources.local import enc


def plan(old: Path, webhook_file: Path | None = None) -> dict:
    """只读：算出要写什么、有什么问题。"""
    old = old.expanduser().resolve()
    rj = lambda n, d: config.read_json(old / n, d)
    c = json.loads((old / "config.json").read_text("utf-8"))
    project = old / c.get("project_dir", "")
    url = c["board_url"]
    patch = {"board": {"type": "feishu", "base_token": c["base_token"], "table_id": c["table_id"], "url": url, "base_url": url.split("?")[0]},
             "chat_blacklist": c.get("chat_blacklist", []), "ignore_rules": c.get("ignore_rules", []), "timeout": c.get("claude_timeout", 1800),
             # 旧目录里是后台跑的卡片会话，不能当成「你在本机做了什么」
             "sources": {s.name: {"enabled": True, **({"skip": [enc(old)]} if s.name in ("agent_sessions", "agent_memory") else {})}
                         for s in sources.BUILTIN}}
    warn, cards = [], {}
    for cid, st in rj("state/sessions.json", {}).items():
        n = {k: v for k, v in st.items() if k not in ("pending", "cost")}
        n.update(dir=str(project / cid), cwd=str(project))
        if st.get("pending"):
            warn.append(f"卡片 {cid} 有一条投递给开着的会话、还没回收的指令，请先等旧版处理完")
        if (st.get("attempt") or {}).get("kind") == "publish":
            n["phase"] = "error"
        if not (project / cid).is_dir():
            warn.append(f"卡片 {cid} 的文件目录不在了：{project / cid}")
        cards[cid] = n
    col, last = rj("state/collect.json", {}), None
    if col.get("last_end"):
        last = {"sources": {s.name: col["last_end"] for s in sources.BUILTIN}, "last_dir": col.get("last_dir", ""), "last_ok": col["last_end"]}
    hook = {}
    if webhook_file and webhook_file.expanduser().exists():
        w = json.loads(webhook_file.expanduser().read_text("utf-8"))
        hook = {"feishu_webhook": w.get("webhook_url", ""), "feishu_webhook_secret": w.get("secret") or w.get("webhook_secret") or ""}
    if not hook.get("feishu_webhook"):
        warn.append("没找到通知机器人地址，迁移后要用 /foreman:setup 补上")
    return {"old": str(old), "config": patch, "cards": cards, "collect": last, "ledger": rj("state/global.json", {}),
            "reminded": rj("state/self_reminded.json", {}), "secrets": hook, "warnings": warn}


def summary(p: dict) -> str:
    c, home = p["config"], config.home()
    rows = [f"从 {p['old']} 导入到 {home}（旧目录不改动、不移动）",
            f"- 看板：沿用原来的那张，只给「进度」补上「人工接管中」选项",
            f"- 忽略规则 {len(c['ignore_rules'])} 条，屏蔽的群 {len(c['chat_blacklist'])} 个",
            f"- 卡片会话 {len(p['cards'])} 个（在原目录续接）：" + "、".join(f"{k[-6:]}={v.get('phase')}" for k, v in p["cards"].items()),
            f"- 台账 {len(p['ledger'].get('cards', {}))} 张卡，提醒记录 {len(p['reminded'])} 条",
            f"- 采集从 {(p['collect'] or {}).get('last_ok', '今天 0 点')} 接着取",
            f"- 通知机器人：{'已找到' if p['secrets'].get('feishu_webhook') else '没找到'}"]
    exist = [k for k in p["cards"] if (home / "state" / "cards" / f"{k}.json").exists()]
    if exist:
        rows.append(f"- ⚠️ 有 {len(exist)} 张卡在新目录里已有状态，会被旧数据覆盖（覆盖前先备份）")
    return "\n".join(rows + [f"⚠️ {w}" for w in p["warnings"]])


def apply(p: dict) -> Path:
    """写入前先备份新目录里已有的配置和状态。返回备份位置。"""
    if any("还没回收" in w for w in p["warnings"]):
        raise RuntimeError("旧版还有没处理完的卡片，先等它结束再迁移")
    home = config.home()
    bak = home / "backup" / f"{datetime.now():%Y%m%d_%H%M%S}"
    bak.mkdir(parents=True)
    for n in ("config.json", "secrets.json", "state"):
        s = home / n
        if s.is_dir():
            shutil.copytree(s, bak / n)
        elif s.exists():
            shutil.copy2(s, bak / n)
    cfg = config.update(p["config"])
    for k, v in p["secrets"].items():
        config.set_secret(k, v)
    for cid, st in p["cards"].items():
        config.write_json(home / "state" / "cards" / f"{cid}.json", st)
    config.write_json(home / "state" / "global.json", p["ledger"])
    config.write_json(home / "state" / "self_reminded.json", p["reminded"])
    if p["collect"]:
        config.write_json(home / "state" / "collect.json", p["collect"])
    FeishuBoard(cfg).ensure_options()
    return bak
