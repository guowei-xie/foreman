"""本机数据目录与配置。所有个人信息只存在这里（默认 ~/.foreman），不进代码仓库。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULTS: dict = {
    "agent": "claude",
    "board": {"type": "feishu"},                     # base_token / table_id / url
    "notify": {"type": "feishu_webhook"},            # 推送地址在 secrets.json
    "profile": {"role": "", "duties": ""},
    "sources": {},                                   # 名称 -> {"enabled": bool, ...选项}
    "ignore_rules": [],
    "chat_blacklist": [],
    "brief": {"sections": ["new", "self", "revive", "updates", "done", "merged", "hints", "overview"],
              "detail": "标准", "max_new": 5, "preference": "", "time": "08:30", "weekdays": [1, 2, 3, 4, 5]},
    "repos": [],                                     # {"name","path","base","test":[...]}；为空则只接文档类任务
    "readonly_commands": [],                         # 自己登记的只读命令：{"command": "...", "desc": "..."}
    "poll_seconds": 120,
    "timeout": 1800,
    "archive_days": 7,
    "takeover_remind_hours": 24,
    "collect_retry": {"times": 3, "wait_seconds": 600},
    "consent": "",
}


def home() -> Path:
    return Path(os.environ.get("FOREMAN_HOME") or "~/.foreman").expanduser()


def write_json(path: Path, data, private: bool = False) -> None:
    """先写临时文件再替换，中途断电也不会留下半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.touch(mode=0o600 if private else 0o644)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(path)


def read_json(path: Path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def raw() -> dict:
    return read_json(home() / "config.json", {})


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


SECTIONS = {"new": "新建议", "self": "要你亲自处理", "revive": "搁置后又有变化", "updates": "已有卡片进展",
            "done": "你已自己做完", "merged": "已合并的重复建议", "hints": "疑似重复提醒", "overview": "全局概览"}
DETAILS = ("简要", "标准", "详细")


def validate(cfg: dict) -> None:
    b = cfg["brief"]
    bad = [s for s in b["sections"] if s not in SECTIONS]
    if bad:
        raise ValueError(f"没有这些简报板块：{bad}；可选：{list(SECTIONS)}")
    if b["detail"] not in DETAILS:
        raise ValueError(f"详略只能是 {DETAILS}")
    if not isinstance(b["max_new"], int) or not 0 <= b["max_new"] <= 20:
        raise ValueError("max_new 要在 0~20 之间")
    try:
        h, m = map(int, str(b["time"]).split(":"))
        assert 0 <= h < 24 and 0 <= m < 60
    except (ValueError, AssertionError):
        raise ValueError("time 要写成 HH:MM，如 08:30") from None
    if not b["weekdays"] or any(d not in range(1, 8) for d in b["weekdays"]):
        raise ValueError("weekdays 用 1~7 表示周一到周日")
    for r in cfg["repos"]:
        if not Path(r.get("path", "")).is_absolute() or not r.get("name") or not r.get("base"):
            raise ValueError("登记仓库要有 name、path（绝对路径）、base（基线分支）")
        if not isinstance(r.get("test", []), list):
            raise ValueError('test 要写成参数列表，如 ["python3", "-m", "pytest"]')
    for c in cfg["readonly_commands"]:
        if not c.get("command"):
            raise ValueError("readonly_commands 每项都要有 command")


def secrets() -> dict:
    return read_json(home() / "secrets.json", {})


def set_secret(key: str, value) -> None:
    write_json(home() / "secrets.json", {**secrets(), key: value}, private=True)
