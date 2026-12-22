from __future__ import annotations

import json
from datetime import timedelta

from .base import Ctx, Source, iso


class FeishuAgenda(Source):
    name, title = "feishu_agenda", "飞书日历和任务"
    desc = "今明两天的日程，以及你未完成的飞书任务"
    material = "- 日历任务.md：今明两天日程、用户的未完成飞书任务"
    scopes = ("calendar:calendar:readonly", "calendar:calendar.event:read", "calendar:calendar:read", "task:task:read", "task:tasklist:read")
    timeout = 180

    def collect(self, ctx: Ctx) -> str:
        day = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)
        j = lambda d: json.dumps(d, ensure_ascii=False, indent=1)
        cal = ctx.need(["calendar", "+agenda", "--start", iso(day), "--end", iso(day + timedelta(days=2))], "读日历")
        tasks = ctx.need(["task", "+get-my-tasks", "--complete=false", "--page-all", "--page-limit", "5"], "读任务")
        ctx.write("日历任务.md", f"# 日历（今明两天）\n{j(cal)}\n\n# 我的未完成任务\n{j(tasks)}")
        return "已取"
