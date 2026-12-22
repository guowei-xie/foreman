"""提示词模板：同目录 .md 文件，{{名字}} 处填变量。缺变量直接报错，不会把占位符发给模型。"""
from __future__ import annotations

import re
from pathlib import Path


def fill(name: str, **kw) -> str:
    text = (Path(__file__).parent / f"{name}.md").read_text("utf-8").strip()
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(kw[m.group(1)]), text)
