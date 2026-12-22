from __future__ import annotations

import time
from datetime import datetime, timedelta

from ..util import log
from .base import Ctx, Source, iso

PAGE_GAP = 1.0          # 翻页间隔（秒），避免触发限频
RECENT_DAYS = 3        # 「你是不是已经回过」回看天数


class FeishuChat(Source):
    name, title = "feishu_chat", "飞书聊天"
    desc = "你所在群聊和私聊的新消息，找出谁在等你、什么事有截止时间"
    material = ("- 聊天.md：全部聊天，按会话分组（消息多的在前，广播群可能占大头，挑和用户相关的看）\n"
                "- 近3天与你相关.md：近 3 天 @用户的消息和用户自己发出的消息（不受时间窗限制，含用户回的表情）——判断一件事用户是不是已经回复/处理过")
    scopes = ("search:message", "im:message:readonly", "im:message.group_msg:get_as_user", "im:message.p2p_msg:get_as_user",
              "im:message.reactions:read", "im:chat:read", "contact:user.basic_profile:readonly")
    timeout = 1200

    def _search(self, ctx: Ctx, start: datetime, pages: int, *extra: str) -> list[dict]:
        # 自己逐页取，不用 --page-all：消息多时它连发请求会中途限频，前面取到的也全部作废
        ms, token = [], ""
        for i in range(pages):
            if i:
                time.sleep(PAGE_GAP)
            d = ctx.need(["im", "+messages-search", "--query", "", "--start", iso(start), "--end", iso(ctx.now), "--page-size", "50",
                          *(["--page-token", token] if token else []), *extra], "拉聊天")
            ms += d.get("messages", [])
            token = d.get("page_token") or ""
            if not d.get("has_more") or not token:
                break
        else:
            log(f"聊天超过 {pages * 50} 条，更早的没有取")
        black = set(ctx.cfg["chat_blacklist"])
        return [m for m in ms if not m.get("deleted") and m.get("msg_type") != "sticker"
                and m.get("chat_name") not in black and m.get("chat_id") not in black]

    def collect(self, ctx: Ctx) -> str:
        me = ctx.me()
        ms = self._search(ctx, ctx.start, 40)
        ctx.shared["messages"] = ms
        ctx.write("聊天.md", "# 聊天记录（按会话，消息多的在前）\n" + _by_chat(ms, me))
        parts, lost, since = [], [], ctx.now - timedelta(days=RECENT_DAYS)
        for t, extra in (("@你的消息", ["--is-at-me"]), ("你发出的消息", ["--sender", me])):
            try:
                body = _by_chat(self._search(ctx, since, 10, *extra), me)
            except Exception as e:                    # 聊天本身已取全，这两份只是旁证，不因此整体作废
                log(f"「{t}」没取到：{e}")
                lost.append(t)
                body = "（今天没取到。判断一件事用户是否已处理时要更保守，拿不准就不列）"
            parts.append(f"\n# {t}（近 {RECENT_DAYS} 天）\n" + body)
        ctx.write("近3天与你相关.md", "\n".join(parts))
        return f"{len(ms)} 条" + (f"（{'、'.join(lost)}没取到）" if lost else "")

    # ---- 「要你亲自处理」推送前的核实
    def find(self, ctx: Ctx, mid: str) -> dict | None:
        out = ctx.lark(["im", "+messages-mget", "--message-ids", mid])
        if not out.get("ok"):
            raise RuntimeError(out.get("error"))
        return next((m for m in (out.get("data") or {}).get("messages") or [] if not m.get("deleted")), None)

    def handled(self, ctx: Ctx, ask: dict) -> str:
        """原消息之后，你在同一会话（话题）里发过言或回过表情 → 返回说明；否则空串。"""
        me = ctx.me()
        if ask.get("thread_id"):
            args = ["im", "+threads-messages-list", "--thread", ask["thread_id"], "--order", "asc"]
        else:
            args = ["im", "+chat-messages-list", "--chat-id", ask["chat_id"], "--start", iso(sent_at(ask)), "--end", iso(ctx.now), "--order", "asc"]
        ms = ctx.need(args + ["--page-all", "--page-limit", "6", "--page-size", "50"], "回原会话核实").get("messages", [])
        ids = [m.get("message_id") for m in ms]
        after = ms[ids.index(ask["message_id"]) + 1:] if ask["message_id"] in ids else ms
        for m in [ask, *after]:
            if any((d.get("operator") or {}).get("operator_id") == me for d in (m.get("reactions") or {}).get("details") or []):
                return f"你在 {m.get('create_time')} 的消息上回过表情"
        return next((f"你在 {m.get('create_time')} 回复过" for m in after if (m.get("sender") or {}).get("id") == me), "")


def sent_at(m: dict) -> datetime:
    return datetime.strptime(m["create_time"][:16], "%Y-%m-%d %H:%M")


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
