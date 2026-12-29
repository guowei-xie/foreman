from __future__ import annotations

import time
from datetime import datetime, timedelta

from .. import lark
from ..util import log
from .base import Ctx, Source, iso

RECENT_DAYS = 3        # 「你是不是已经回过」回看天数
MAX_CHATS, QUIET = 200, 8       # 最多看多少个会话；连续这么多个会话没有新消息就停（列表按活跃时间排）
CHAT_PAGES = 10                 # 单个会话最多取多少页（每页 50 条）


class FeishuChat(Source):
    name, title = "feishu_chat", "飞书聊天"
    desc = "你所在群聊和私聊的新消息，找出谁在等你、什么事有截止时间"
    material = ("- 聊天.md：全部聊天，按会话分组（消息多的在前，广播群可能占大头，挑和用户相关的看）\n"
                "- 近3天与你相关.md：近 3 天 @用户的消息和用户自己发出的消息（不受时间窗限制，含用户回的表情）——判断一件事用户是不是已经回复/处理过")
    scopes = ("search:message", "im:message:readonly", "im:message.group_msg:get_as_user", "im:message.p2p_msg:get_as_user",
              "im:message.reactions:read", "im:chat:read", "contact:user.basic_profile:readonly")
    timeout = 1200

    def _chats(self, ctx: Ctx):
        """按最近活跃排的会话，屏蔽的跳过。"""
        black, token = set(ctx.cfg["chat_blacklist"]), ""
        while True:
            d = ctx.need(["im", "+chat-list", "--types", "p2p,group", "--sort", "active_time", "--page-size", "50",
                          *(["--page-token", token] if token else [])], "列会话")
            yield from (c for c in d.get("chats") or [] if c.get("name") not in black and c["chat_id"] not in black)
            token = d.get("page_token") or ""
            if not d.get("has_more") or not token:
                return

    def _read(self, ctx: Ctx, chat: dict, since: datetime) -> list[dict]:
        """一个会话里 since 之后的消息，话题回复展开成单条。"""
        ms, token = [], ""
        for _ in range(CHAT_PAGES):
            d = ctx.need(["im", "+chat-messages-list", "--chat-id", chat["chat_id"], "--start", iso(since), "--end", iso(ctx.now),
                          "--page-size", "50", *(["--page-token", token] if token else [])], f"读「{chat.get('name')}」")
            for m in d.get("messages") or []:
                ms += [m, *(m.pop("thread_replies", None) or [])]
            token = d.get("page_token") or ""
            if not d.get("has_more") or not token:
                break
        else:
            log(f"「{chat.get('name')}」消息太多，只取了最近 {CHAT_PAGES * 50} 条")
        return [{**m, "chat_id": chat["chat_id"], "chat_name": chat.get("name"), "chat_type": chat.get("chat_mode")} for m in ms]

    def _late_replies(self, ctx: Ctx) -> list[dict]:
        """补逐会话读不到的：很早的话题里的新回复。只有搜索接口能查，而它的限频和我们取多少无关、时好时坏，所以快速试几次就算。"""
        for i in range(4):
            if i:
                time.sleep(5)
            out = lark.call(["im", "+messages-search", "--query", "", "--start", iso(ctx.start), "--end", iso(ctx.now), "--page-size", "50"], retries=1)
            if out.get("ok"):
                return (out.get("data") or {}).get("messages") or []
        log("聊天搜索接口限频，很早的话题里的新回复这次可能没取到")
        return []

    def collect(self, ctx: Ctx) -> str:
        me, since = ctx.me(), min(ctx.start, ctx.now - timedelta(days=RECENT_DAYS))
        found, lost, quiet = {}, [], 0
        for i, c in enumerate(self._chats(ctx)):
            if quiet >= QUIET or i >= MAX_CHATS:
                break
            try:
                ms = self._read(ctx, c, since)
            except Exception as e:                    # 个别会话读不了（如没有权限）不影响其他会话
                log(f"会话没取到：{e}")
                lost.append((c.get("name"), e))
                if len(lost) >= 5 and not found:
                    raise
                continue
            quiet = 0 if ms else quiet + 1
            found.update((m["message_id"], m) for m in ms)
        if lost and not found:
            raise lost[-1][1]
        black = set(ctx.cfg["chat_blacklist"])
        for m in self._late_replies(ctx):
            if m.get("chat_name") not in black and m.get("chat_id") not in black:
                found.setdefault(m["message_id"], m)
        ms = [m for m in found.values() if not m.get("deleted") and m.get("msg_type") != "sticker" and m.get("create_time")]
        new = [m for m in ms if sent_at(m) >= ctx.start.replace(second=0, microsecond=0)]
        ctx.shared["messages"] = new
        ctx.write("聊天.md", "# 聊天记录（按会话，消息多的在前）\n" + _by_chat(new, me))
        mine = [m for m in ms if (m.get("sender") or {}).get("id") == me or _reacted(m, me)]
        at = [m for m in ms if any(x.get("id") == me for x in m.get("mentions") or [])]
        ctx.write("近3天与你相关.md", f"# @你的消息（近 {RECENT_DAYS} 天）\n{_by_chat(at, me)}\n\n# 你发出的、或你回过表情的消息（近 {RECENT_DAYS} 天）\n{_by_chat(mine, me)}")
        return f"{len(new)} 条" + (f"（{len(lost)} 个会话没取到）" if lost else "")

    # ---- 「要你亲自处理」「在等别人」推送前的核实
    def find(self, ctx: Ctx, mid: str) -> dict | None:
        out = ctx.lark(["im", "+messages-mget", "--message-ids", mid])
        if not out.get("ok"):
            raise RuntimeError(out.get("error"))
        return next((m for m in (out.get("data") or {}).get("messages") or [] if not m.get("deleted")), None)

    def _after(self, ctx: Ctx, ask: dict, thread: bool) -> list[dict]:
        """原消息之后，同一话题或会话里的消息。"""
        if thread:
            args = ["im", "+threads-messages-list", "--thread", ask["thread_id"], "--order", "asc"]
        else:
            args = ["im", "+chat-messages-list", "--chat-id", ask["chat_id"], "--start", iso(sent_at(ask)), "--end", iso(ctx.now), "--order", "asc"]
        ms = ctx.need(args + ["--page-all", "--page-limit", "6", "--page-size", "50"], "回原会话核实").get("messages", [])
        ids = [m.get("message_id") for m in ms]
        return ms[ids.index(ask["message_id"]) + 1:] if ask["message_id"] in ids else ms

    def reacted(self, ctx: Ctx, ask: dict) -> bool:
        """你发的消息，对方回过表情没有。@了人的只认被 @ 的人；没 @ 的谁回都算。"""
        me = ctx.me()
        asked = {x.get("id") for x in ask.get("mentions") or []} - {me, None}
        who = {(d.get("operator") or {}).get("operator_id") for d in (ask.get("reactions") or {}).get("details") or []} - {me, None}
        return bool(who & asked if asked else who)

    def handled(self, ctx: Ctx, ask: dict) -> str:
        """原消息之后，你在同一会话（话题）里发过言或回过表情 → 返回说明；否则空串。"""
        me, after = ctx.me(), self._after(ctx, ask, bool(ask.get("thread_id")))
        for m in [ask, *after]:
            if _reacted(m, me):
                return f"你在 {m.get('create_time')} 的消息上回过表情"
        return next((f"你在 {m.get('create_time')} 回复过" for m in after if (m.get("sender") or {}).get("id") == me), "")


def sent_at(m: dict) -> datetime:
    return datetime.strptime(m["create_time"][:16], "%Y-%m-%d %H:%M")


def _reacted(m: dict, me: str) -> bool:
    return any((d.get("operator") or {}).get("operator_id") == me for d in (m.get("reactions") or {}).get("details") or [])


def _render(m: dict, me: str) -> str:
    s = m.get("sender") or {}
    who = "你" if s.get("id") == me else (s.get("name") or s.get("id", "?"))
    if s.get("sender_type") == "app":
        who += "[机器人]"
    body = (m.get("content") or "").strip()
    body = body[:3000] + "…（截断）" if len(body) > 3000 else body
    det = (m.get("reactions") or {}).get("details") or []
    mine = [d.get("emoji_type") for d in det if (d.get("operator") or {}).get("operator_id") == me]
    r = ([f"你回了表情 {'/'.join(map(str, mine))}"] if mine else []) + ([f"另有 {len(det) - len(mine)} 个表情"] if len(det) > len(mine) else [])
    return (f"- [{m.get('create_time')}] {who}（{m.get('msg_type')}，{m.get('message_id')}）：{body}"
            + ("\n  表情：" + "，".join(r) if r else "") + f"\n  链接：{m.get('message_app_link', '')}")


def _by_chat(ms: list[dict], me: str) -> str:
    chats: dict[str, list[dict]] = {}
    for m in ms:
        chats.setdefault(f"{m.get('chat_type', '?')}｜{m.get('chat_name') or m.get('chat_id', '')}", []).append(m)
    return "\n".join(f"\n## {c}（{len(a)} 条）\n" + "\n".join(_render(m, me) for m in sorted(a, key=lambda m: m.get("create_time", "")))
                     for c, a in sorted(chats.items(), key=lambda kv: -len(kv[1])))
