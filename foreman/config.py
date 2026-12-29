"""本机数据目录与配置。所有个人信息只存在这里（默认 ~/.foreman），不进代码仓库。"""
from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path

from . import rhythm

DEFAULTS: dict = {
    "agent": "claude",
    "board": {"type": "feishu"},                     # base_token / table_id / url
    "notify": {"type": "feishu_webhook", "product": "速读"},      # 推送地址在 secrets.json；product：交付通知里放「速读」版还是只放「结论」
    "product": {"max_chars": 800},                   # 产物默认展开的部分最多多少字，0 = 不限
    "profile": {"role": "", "duties": ""},
    "sources": {},                                   # 名称 -> {"enabled": bool, ...选项}
    "ignore_rules": [],
    "chat_blacklist": [],
    "brief": {"sections": ["new", "self", "waiting", "revive", "updates", "done", "merged", "hints", "overview"],
              "detail": "标准", "max_new": 5, "preference": "",
              "auto": False},                        # True = 直接执行：新建议不等你拖，做完和简报一起汇报；改代码的除外
    "rhythm": {"briefs": [rhythm.DAILY], "quiet": [], "pause": []},      # 字段说明见 rhythm.py
    "repos": [],                                     # {"name","path","base","test":[...]}；为空则只接文档类任务
    "readonly_commands": [],                         # 自己登记的只读命令：{"command": "...", "desc": "..."}
    "preplan": True,                                 # 出建议时就把 plan 备好，拖一次直接执行；False = 拖了再出 plan、审核后执行
    "learn": True,                                   # 每周总结一次你的选择，发现规律就提议记成偏好；你同意才生效
    "situation": True,                               # 从材料里发现「近期情况」就提议记下；你同意才生效。自己说的不受影响
    "waiting_days": 2,                               # 你问了别人，几个工作日没回就在简报里提一次；0 = 不提
    "poll_seconds": 120,
    "timeout": 1800,
    "archive_days": 7,
    "takeover_remind_hours": 24,
    "collect_retry": {"times": 3, "wait_seconds": 600},
    "consent": "",
}


def home() -> Path:
    return Path(os.environ.get("FOREMAN_HOME") or "~/.foreman").expanduser()


def retry(fn, times: int = 100):
    """Windows 上别的进程正好开着同一个文件时，替换和读取会短暂被拒。"""
    for i in range(times):
        try:
            return fn()
        except PermissionError:
            if os.name != "nt" or i == times - 1:
                raise
            time.sleep(0.05)


def write_json(path: Path, data, private: bool = False) -> None:
    """先写临时文件再替换，中途断电也不会留下半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.touch(mode=0o600 if private else 0o644)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    retry(lambda: tmp.replace(path))


def read_json(path: Path, default):
    return json.loads(retry(lambda: path.read_text("utf-8"))) if path.exists() else default


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def raw() -> dict:
    return _upgrade(read_json(home() / "config.json", {}))


def _upgrade(d: dict) -> dict:
    """0.2 及以前只有一个推送时间，写在 brief 里；转成一份简报。"""
    b = d.get("brief") or {}
    if "time" in b or "weekdays" in b:
        t, w = b.pop("time", rhythm.DAILY["at"][0]), b.pop("weekdays", rhythm.DAILY["weekdays"])
        d.setdefault("rhythm", {}).setdefault("briefs", [{"name": rhythm.DEFAULT_NAME, "at": [t], "weekdays": w}])
    return d


def load() -> dict:
    return _merge(DEFAULTS, raw())


def save(cfg: dict) -> None:
    write_json(home() / "config.json", cfg, private=True)


def update(patch: dict) -> dict:
    """把 patch 并进配置（字典逐层合并，列表整体替换），只存用户改过的部分。"""
    new = _merge(raw(), patch)
    validate(_merge(DEFAULTS, new))
    save(new)
    return load()


SECTIONS = {"new": "新建议", "self": "要你亲自处理", "waiting": "在等别人", "revive": "搁置后又有变化", "updates": "已有卡片进展",
            "done": "你已自己做完", "merged": "已合并的重复建议", "hints": "疑似重复提醒", "overview": "全局概览"}
PRODUCT_NOTES = ("速读", "结论")
DETAILS = ("简要", "标准", "详细")


def validate(cfg: dict) -> None:
    rhythm.validate(cfg["rhythm"])
    _content(cfg["brief"])
    for e in cfg["rhythm"]["briefs"]:
        _content(rhythm.content(cfg["brief"], e))
    if not isinstance(cfg["poll_seconds"], int) or not 60 <= cfg["poll_seconds"] <= 86400:
        raise ValueError("poll_seconds 要在 60~86400 秒之间")
    for k in ("preplan", "learn", "situation"):
        if not isinstance(cfg[k], bool):
            raise ValueError(f"{k} 只能是 true 或 false")
    if type(cfg["waiting_days"]) is not int or not 0 <= cfg["waiting_days"] <= 30:
        raise ValueError("waiting_days 要在 0~30 之间，0 表示不提")
    if cfg["notify"].get("product") not in PRODUCT_NOTES:
        raise ValueError(f"notify.product 只能是 {PRODUCT_NOTES}")
    n = cfg["product"].get("max_chars")
    if type(n) is not int or (n and not 200 <= n <= 10000):
        raise ValueError("product.max_chars 要在 200~10000 之间，0 表示不限")
    for r in cfg["repos"]:
        if not Path(r.get("path", "")).is_absolute() or not r.get("name") or not r.get("base"):
            raise ValueError("登记仓库要有 name、path（绝对路径）、base（基线分支）")
        if not isinstance(r.get("test", []), list):
            raise ValueError('test 要写成参数列表，如 ["python3", "-m", "pytest"]')
    for x in (cfg["sources"].get("commands") or {}).get("items") or []:
        c = x.get("command")
        if not x.get("name") or not isinstance(c, list) or not c or not all(isinstance(a, str) for a in c):
            raise ValueError('自定义命令每项都要有 name 和 command，command 写成参数列表，如 ["/绝对路径/命令", "list"]')
    for c in cfg["readonly_commands"]:
        if not c.get("command"):
            raise ValueError("readonly_commands 每项都要有 command")


def _content(b: dict) -> None:
    extra = set(b) - set(DEFAULTS["brief"])
    if extra:
        raise ValueError(f"brief 里没有这些设置：{sorted(extra)}（时间和日期在 rhythm.briefs 里改）")
    bad = [s for s in b["sections"] if s not in SECTIONS]
    if bad:
        raise ValueError(f"没有这些简报板块：{bad}；可选：{list(SECTIONS)}")
    if b["detail"] not in DETAILS:
        raise ValueError(f"详略只能是 {DETAILS}")
    if not isinstance(b["max_new"], int) or not 0 <= b["max_new"] <= 20:
        raise ValueError("max_new 要在 0~20 之间")
    if not isinstance(b["auto"], bool):
        raise ValueError("auto 只能是 true 或 false")


def secrets() -> dict:
    return read_json(home() / "secrets.json", {})


def set_secret(key: str, value) -> None:
    write_json(home() / "secrets.json", {**secrets(), key: value}, private=True)
