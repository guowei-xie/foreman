"""飞书群自定义机器人（卡片 2.0）。推送地址和签名密钥在 secrets.json。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.request

from .. import config
from ..util import log, tidy
from .base import Note, Notifier

COLOR = {"me": "orange", "done": "green", "err": "red", "info": "blue"}


def _md(text: str, **kw) -> dict:
    return {"tag": "markdown", "content": text, **kw}


def _btn(label: str, url: str, primary: bool) -> dict:
    return {"tag": "column", "width": "auto", "elements": [{
        "tag": "button", "text": {"tag": "plain_text", "content": label}, "type": "primary_filled" if primary else "default",
        "size": "small", "behaviors": [{"type": "open_url", "default_url": url}]}]}


class FeishuWebhook(Notifier):
    def __init__(self, board=None):
        self.board = board

    def render(self, n: Note) -> dict:
        color, els = COLOR.get(n.kind, "blue"), []
        if n.body:
            els.append(_md(tidy(n.body)))
        if n.focus:
            els.append({"tag": "column_set", "background_style": f"{color}-50", "horizontal_spacing": "8px", "columns": [
                {"tag": "column", "width": "weighted", "weight": 1, "padding": "8px 12px", "elements": [_md(tidy(n.focus))]}]})
        els += [_md(f"**{h}**\n" + "\n".join(f"- {tidy(r)}" for r in rows)) for h, rows in n.sections if rows]
        if n.table:
            head, *rows = n.table
            els.append({"tag": "table", "page_size": 10, "row_height": "auto",
                        "columns": [{"name": f"c{i}", "display_name": h, "data_type": "text"} for i, h in enumerate(head)],
                        "rows": [{f"c{i}": c for i, c in enumerate(r)} for r in rows]})
        if n.fold:
            els.append({"tag": "collapsible_panel", "expanded": False, "header": {"title": {"tag": "plain_text", "content": "其余要点（点开看）"}},
                        "elements": [_md(tidy(n.fold))]})
        if n.how:
            els.append(_md(f"<font color='grey'>{n.how}</font>", text_size="notation"))
        if self.board:
            btns = [_btn("看完整产物", n.link, True)] if n.link else []
            btns += [_btn("打开这张卡片", self.board.url(n.card), not n.link)] if n.card else []
            if not n.link:
                btns.append(_btn("打开看板", self.board.url(), not n.card))
            els.append({"tag": "column_set", "horizontal_spacing": "8px", "columns": btns})
        return {"schema": "2.0", "config": {"summary": {"content": f"{n.title} {n.sub}".strip()}},
                "header": {"title": {"tag": "plain_text", "content": n.title}, "template": color,
                           **({"subtitle": {"tag": "plain_text", "content": n.sub}} if n.sub else {})},
                "body": {"vertical_spacing": "12px", "elements": els}}

    def send(self, note: Note) -> bool:
        sec = config.secrets()
        if not sec.get("feishu_webhook"):
            log("没有配置通知机器人，通知未发出：" + note.title)
            return False
        body = {"msg_type": "interactive", "card": self.render(note)}
        if sec.get("feishu_webhook_secret"):
            ts = str(int(time.time()))
            sign = base64.b64encode(hmac.new(f"{ts}\n{sec['feishu_webhook_secret']}".encode(), b"", hashlib.sha256).digest())
            body.update(timestamp=ts, sign=sign.decode())
        req = urllib.request.Request(sec["feishu_webhook"], json.dumps(body, ensure_ascii=False).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                resp = json.loads(r.read() or b"{}")
            if resp.get("code", 0) != 0:
                log(f"通知被拒：{resp}")
                return False
            return True
        except Exception as e:
            log(f"通知失败：{type(e).__name__} {e}")
            return False
