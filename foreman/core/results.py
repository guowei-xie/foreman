"""从会话回复里取出格式完整的结果。"""
from __future__ import annotations

import re

HINT = {
    "plan": "===PLAN=== 接 plan 全文，再 ===SUMMARY=== 接摘要",
    "exec": "已完成：===DELIVERY=== 接产物摘要，再 ===FACTS===；需要用户拍板：===ASK=== 接问题",
    "json": "===JSON=== 接一个 JSON，再 ===END===",
}
HINT["revise"] = HINT["plan"]


def complete(text: str, kind: str) -> str | None:
    if kind in ("plan", "revise"):
        m = re.search(r"===PLAN===\s*(\S.*?)===SUMMARY===\s*(\S.*)", text, re.S)
        return m.group(0) if m else None
    if kind == "exec":
        m = re.search(r"===(?:ASK|DELIVERY)===[ \t]*\n\s*(?!===)\S.*", text, re.S)
        return m.group(0) if m else None
    m = re.search(r"===JSON===\s*(\{.*\})\s*===END===", text, re.S)
    return m.group(1) if m else None


def pick(texts: list[str], kind: str) -> str | None:
    """从后往前找第一条格式完整的：后面的收尾闲话不会盖掉它。"""
    return next((r for t in reversed(texts) if (r := complete(t, kind))), None)
