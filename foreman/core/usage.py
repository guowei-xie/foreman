"""给「改设置」用的现状：现在怎么设的、近一个月实际用得怎样。只读，不调模型。"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from .. import config, rhythm, sources
from ..boards.base import LANE_DONE, LANE_SUGGEST
from . import learn, situation, waiting
from .app import App


def overview(app: App, now: datetime | None = None) -> dict:
    now, cfg = now or datetime.now(), app.cfg
    cut, week = f"{now - timedelta(days=30):%Y-%m-%d}", f"{now - timedelta(days=7):%Y-%m-%d}"
    born = lambda c: str(c.get("生成日期") or "")[:10]
    cards = [c for c in learn.others(app.board.read()) if born(c) >= cut]
    shelved = [c for c in cards if c["搁置/归档"] and c.get("状态") != LANE_DONE]
    idle = [c for c in cards if not c["搁置/归档"] and c.get("状态") == LANE_SUGGEST]
    title, runs, bad = {s.name: s.title for s in sources.BUILTIN}, 0, Counter()
    for f in (app.home / "data").glob("????-??-??*/来源.json"):
        if f.parent.name[:10] >= week and "_预览" not in f.parent.name:
            runs += 1
            bad.update(config.read_json(f, {}).get("failed") or {})
    log = app.home / "state" / "foreman.log"
    denied = [l[20:180] for l in log.read_text("utf-8", errors="replace").splitlines()[-2000:] if "权限拒绝" in l and l[:10] >= week] if log.exists() else []
    b, on = cfg["brief"], {s.name for s in sources.enabled(cfg)}
    return {
        "节奏": rhythm.describe(cfg, now), "岗位": cfg["profile"],
        "简报": {"板块": [config.SECTIONS[s] for s in b["sections"]], "详略": b["detail"], "每份最多新建议": b["max_new"], "偏好": b["preference"]},
        "直接执行": "开" if b["auto"] else "关",
        "预出 plan": "开" if cfg["preplan"] else "关",
        "从选择里学偏好": {"开关": "开" if cfg["learn"] else "关", "上次总结": learn.load()["last"][:16].replace("T", " ") or "还没有",
                    "已记住": [{k: x[k] for k in ("id", "方面", "偏好", "日期")} for x in learn.load()["items"]]},
        "近期情况": {"自动发现": "开" if cfg["situation"] else "关", "生效中": [{k: x[k] for k in ("id", "内容", "截止", "来源")} for x in situation.active()]},
        "在等别人": {"几个工作日没回就提": cfg["waiting_days"] or "关", "正在等": waiting.listing(app)},
        "信息源": {"开着": [title[n] for n in title if n in on], "没开": [title[n] for n in title if n not in on]},
        "指定读取的表格": {title[n]: [t["name"] for t in cfg["sources"][n]["tables"]] for n in title if (cfg["sources"].get(n) or {}).get("tables")},
        "自定义命令": [x["name"] for x in (cfg["sources"].get("commands") or {}).get("items") or []],
        "忽略规则": cfg["ignore_rules"], "屏蔽的群": cfg["chat_blacklist"], "代码仓库": [r["name"] for r in cfg["repos"]],
        "近 30 天的建议": {"总数": len(cards), "搁置": [c["标题"] for c in shelved][-20:], "超过 7 天没动": [c["标题"] for c in idle if born(c) < week][-20:],
                      "交给过 agent 或已完成": len(cards) - len(shelved) - len(idle)},
        "近 7 天": {"采集次数": runs, "没取到的来源": {title.get(k, k): n for k, n in bad.items()}, "被拒绝的操作": denied[-5:]},
    }
