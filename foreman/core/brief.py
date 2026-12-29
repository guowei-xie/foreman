"""简报：板块、顺序、详略、条数由配置决定，排版统一在这里生成。"""
from __future__ import annotations

import re
from datetime import datetime

from .. import rhythm
from ..notify.base import Note
from ..util import clip, redact, tidy
from .app import App

HEADS = {"new": "🆕 新建议 {n} 条（在「建议」泳道，要做就拖到「交给 agent」）", "self": "🙋 要你亲自处理", "waiting": "⏳ 在等别人（只提这一次）", "revive": "🔁 搁置后又有新变化，已放回「建议」",
         "updates": "📌 已有卡片有新进展", "done": "✅ 你已自己做完，已移到「完成」", "merged": "🔗 重复的建议已合并",
         "hints": "⚠️ 进行中的卡片疑似重复", "overview": "🧭 全局"}
WHY = {"简要": 0, "标准": 40, "详细": 120}


def title(entry: dict | None, now: datetime) -> str:
    e = entry or rhythm.DAILY
    icon = "📚" if e.get("kind") == "recap" else "☀️" if now.hour < 15 else "🌙"
    return f"{icon} {e['name']} {now:%m-%d}" + (f" {now:%H:%M}" if len(e["at"]) > 1 else "")


def build(app: App, data: dict) -> Note:
    """data：collect 整理好的结果。每条 = {标题, id?, 链接?, 优先级?, 说明, 详述?}"""
    b = app.cfg["brief"]
    n = WHY[b["detail"]]

    def plan(p: dict | None) -> str:
        if not p:
            return ""
        return "　📋" + (" " + clip(tidy(p["一句话"]).replace("\n", " "), max(n, 60)) if n else "") + (f"（{p['待你定']} 点待你定）" if p["待你定"] else "")

    def reply(x: dict) -> str:                        # 群里有别人、只发结论的，不把要点亮出来
        if not n or not x.get("要点") or app.cfg["notify"]["product"] == "结论":
            return ""
        return "\n　💬 参考要点：" + clip(tidy(x["要点"]).replace("\n", " "), 120)

    def result(x: dict) -> str:
        """直接执行的一条：结论、报告、要你做的事。"""
        r = x["run"]
        head = f"**{x.get('优先级') or 'P2'}** [{x['标题']}]({app.board.url(x['id'])})"
        if r["kind"] == "doing":
            return redact(f"⏳ {head}　还在做")
        first, *more = [l.strip() for l in (r.get("要点") or "").splitlines() if l.strip()] or [""]
        focus = first + ("：" if more and more[0].startswith("- ") else "；" if more else "") + "；".join(l.removeprefix("- ").rstrip("。；") for l in more)
        what = {"done": "", "me": "停下来等你定。", "err": "出错了，拖回「交给 agent」可重试。"}.get(r["kind"], "")
        return redact({"done": "✅", "me": "❓", "err": "❌"}.get(r["kind"], "·") + f" {head}" + (f"　[打开报告]({r['链接']})" if r.get("链接") else "")
                      + f"　{what}{clip(tidy(r.get('结论') or '').replace(chr(10), ' '), 150)}" + (f"\n　{tidy(focus)}" if focus else ""))

    def row(x: dict) -> str:
        url = app.board.url(x["id"]) if x.get("id") else ""
        why = x.get("详述") if b["detail"] == "详细" and x.get("详述") else x.get("说明")
        why = clip(tidy(why or "").replace("\n", " "), n) if n else ""
        return redact((f"**{x['优先级']}** " if x.get("优先级") else "") + (f"[{x['标题']}]({url})" if url else x["标题"])
                      + (f"　[打开]({x['链接']})" if x.get("链接") else f"　📧 {x['出处']}" if x.get("出处") else "") + (f"　<font color='grey'>{why}</font>" if why else "") + plan(x.get("plan")) + reply(x))

    secs = [("🔔 升级后的变化（只提醒这一次）", [data["notice"]])] if data.get("notice") else []
    ran = [x for x in data.get("new") or [] if x.get("run")]
    rest = [x for x in data.get("new") or [] if not x.get("run")]
    for k in b["sections"]:
        rows = [redact(clip(tidy(data["overview"]).replace("\n", " "), 160))] if k == "overview" and data.get("overview") else \
            [row(x) for x in data.get(k) or []] if k != "overview" else []
        if k == "new":
            if ran:
                secs.append((f"⚡ 已直接执行 {len(ran)} 条" + ("，还在做的做完单独通知" if any(x["run"]["kind"] == "doing" for x in ran) else ""), [result(x) for x in ran]))
            rows = [row(x) for x in rest]
            if data.get("auto") and rows:             # 预览不动手
                secs.append((f"🆕 新建议 {len(rows)} 条（正式出简报时会直接执行，改代码的、疑似重复的和来自邮件的除外）", rows))
                continue
        if rows:
            ready = k == "new" and any(x.get("plan") for x in rest)
            secs.append((HEADS[k].format(n=len(rows)) + ("；带 📋 的 plan 已备好，拖了直接执行" if ready else ""), rows))
    if data.get("learn"):
        secs.append(("💡 看出了你的一些习惯，要不要记住（在「建议」泳道，你同意才生效）", [row(data["learn"])]))
    if data.get("situation"):
        secs.append(("📍 发现了几条近期情况，要不要记下（在「建议」泳道，你同意才生效）", [row(data["situation"])]))
    if data.get("release"):
        secs.append((f"🆕 主动助理有新版 {data['release']}", ["在 Claude Code 里说「升级主动助理」就行；不升级也照常用，这个版本不再提醒"]))
    warn = [f"{t}今天没取到，下次会补上" for t in data.get("missing") or []] + list(data.get("warnings") or [])
    if warn:
        secs.append(("⚠️ 这份简报不完整", warn))
    counts = [(t, m) for t, m, k in (("已直接执行", len(ran), "new"), ("新建议", len(rest), "new"), ("要你处理", len(data.get("self") or []), "self"))
              if k in b["sections"] and (m or t != "已直接执行")]
    return Note(title=data.get("title") or title(None, datetime.now()), sub=" · ".join(f"{t} {m}" for t, m in counts) if any(m for _, m in counts) else "",
                body="" if secs else "没有新内容，也没有需要你处理的事。", sections=secs)


def as_text(note: Note) -> str:
    """终端里预览和本机存档用：去掉飞书卡片的颜色标记。"""
    return re.sub(r"</?font[^>]*>", "", "\n\n".join(x for x in (f"# {note.title}" + (f"\n{note.sub}" if note.sub else ""), note.body,
                                  *(f"## {h}\n" + "\n".join(f"- {r}" for r in rows) for h, rows in note.sections)) if x))


SAMPLE = {
    "title": "☀️ 每日简报 01-15",
    "new": [{"标题": "给小王整理测试清单", "优先级": "P0", "说明": "小王周三开测，在等清单", "详述": "小王周三开始测试新版报表，昨天在项目群问清单什么时候能给，目前只有零散的聊天记录",
             "plan": {"一句话": "从聊天记录里归出 20 条用例，按模块列成清单", "待你定": 1}},
            {"标题": "汇总本周用户反馈", "优先级": "P1", "说明": "周五例会要用", "详述": "周五例会第一个议题是用户反馈，素材散在三个群里，需要先归类",
             "plan": {"一句话": "汇总三个群的反馈，归类后给出优先级建议", "待你定": 0}}],
    "self": [{"标题": "回复小李的排期问题", "链接": "https://example.com", "说明": "他昨天 17:20 问的，还没人回",
              "要点": "先给大致时间：接口周四能联调；具体排期等周三评审后再定"}],
    "waiting": [{"标题": "确认测试环境地址", "链接": "https://example.com", "说明": "小赵：01-13 问的，还没看到答复"}],
    "updates": [{"标题": "对比两个供应商报价", "说明": "供应商 B 发来了新报价单"}],
    "revive": [], "done": [{"标题": "更新值班表", "说明": "你昨天已发到群里"}],
    "merged": [], "hints": [], "overview": "测试相关的事扎堆在周三前，建议先推测试清单；供应商对比可以放到周四。",
}
