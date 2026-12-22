from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ..util import log
from .base import Ctx, Source

TEXT_EXT = {".md", ".txt", ".csv", ".json", ".sql", ".py", ".yaml", ".yml", ".log"}
MAX_ATTACH, MAX_DOCS, MAX_DOC_CHARS = 200_000, 10, 40_000
_FILE = re.compile(r'<file key="([^"]+)" name="([^"]+)"')
_DOC = re.compile(r"https://[\w.-]+\.(?:feishu\.cn|larksuite\.com)/(?:docx|wiki|docs)/[A-Za-z0-9]+")


def safe(name: str) -> str:
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", name).strip("._")[:80] or "未命名"


class FeishuFiles(Source):
    name, title = "feishu_files", "消息里的附件和云文档"
    desc = "聊天里发来的文本类附件，以及提到的飞书云文档正文（每天最多 10 篇）"
    material = "- 附件/、文档/：消息里的文本附件与云文档"
    scopes = ("im:message:readonly", "docx:document:readonly", "wiki:node:retrieve", "drive:drive.metadata:readonly")
    needs = ("feishu_chat",)

    def collect(self, ctx: Ctx) -> str:
        if "messages" not in ctx.shared:
            raise RuntimeError("飞书聊天没取到，没有附件可读")
        ms, n, d, bad = ctx.shared["messages"], 0, 0, 0
        tmp = ctx.day / "_raw"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            for m in ms:
                for key, name in _FILE.findall(m.get("content") or ""):
                    if Path(name).suffix.lower() not in TEXT_EXT:
                        continue
                    dst = tmp / f"{m['message_id'][-8:]}_{safe(name)}"
                    out = ctx.lark(["im", "+messages-resources-download", "--message-id", m["message_id"], "--file-key", key,
                                    "--type", "file", "--output", dst.name], cwd=tmp)
                    if not out.get("ok") or not dst.exists():
                        bad += 1
                        log(f"附件下载失败：{out.get('error')}")
                        continue
                    ctx.write(f"附件/{dst.name}", dst.read_bytes()[:MAX_ATTACH].decode("utf-8", "replace"))   # 留下的只有脱敏副本
                    n += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        for u in list(dict.fromkeys(u for m in ms for u in _DOC.findall(m.get("content") or "")))[:MAX_DOCS]:
            out = ctx.lark(["docs", "+fetch", "--doc", u, "--doc-format", "markdown"])
            if not out.get("ok"):                    # 多半是没有阅读权限，正常情况
                bad += 1
                continue
            x = out.get("data") or {}
            body = str((x.get("document") or {}).get("content") or x.get("content") or json.dumps(x, ensure_ascii=False))
            t = re.search(r"<title>(.*?)</title>", body)
            name = t.group(1) if t else u.rsplit("/", 1)[-1]
            ctx.write(f"文档/{safe(name)}.md", f"# {name}\n来源：{u}\n\n{body[:MAX_DOC_CHARS]}")
            d += 1
        return f"附件 {n}、文档 {d}" + (f"、读不到 {bad}" if bad else "")
