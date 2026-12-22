from __future__ import annotations

import json
import re
import shutil

from ..util import log
from .base import Ctx, Source, iso


class FeishuMinutes(Source):
    name, title = "feishu_minutes", "飞书妙记"
    desc = "你参加的会议的纪要、待办和逐字稿"
    material = "- 妙记/：会议纪要、待办与逐字稿"
    scopes = ("minutes:minutes:readonly", "minutes:minutes.basic:read", "minutes:minutes.search:read", "minutes:minutes.artifacts:read",
              "minutes:minutes.transcript:export", "vc:note:read")

    def collect(self, ctx: Ctx) -> str:
        toks: list[str] = []
        for who in ("--owner-ids", "--participant-ids"):
            d = ctx.need(["minutes", "+search", who, "me", "--start", iso(ctx.start), "--end", iso(ctx.now), "--page-size", "30"], "查妙记")
            toks += re.findall(r"\bobcn[a-z0-9]{10,}\b", json.dumps(d, ensure_ascii=False))
        n = 0
        for t in dict.fromkeys(toks):
            tmp = ctx.day / "_raw_minutes"
            tmp.mkdir(parents=True, exist_ok=True)
            try:
                out = ctx.lark(["minutes", "+detail", "--minute-tokens", t, "--summary", "--todo", "--transcript", "--output-dir", ".", "--overwrite"], cwd=tmp)
                if not out.get("ok"):
                    log(f"妙记读取失败：{out.get('error')}")
                    continue
                ctx.write(f"妙记/{t}.md", "\n".join([json.dumps(out.get("data"), ensure_ascii=False, indent=1),
                          *(f"\n\n## 逐字稿 {f.name}\n" + f.read_text("utf-8", errors="replace")[:150_000] for f in sorted(tmp.rglob("*")) if f.is_file())]))
                n += 1
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return f"{n} 场"
