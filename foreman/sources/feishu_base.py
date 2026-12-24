"""飞书多维表格：用户指定的任意表，只读。不预设表的用途和列；和 boards/ 里主动助理自己的看板无关。"""
from __future__ import annotations

import re
from datetime import datetime

from ..util import clip
from . import tables
from .base import Ctx
from .tables import CELL, TableSource, change, fit, mask, need

PAGE = 200
LOOKUP = 100                                          # 不在范围内的记录，最多回查这么多条
VOLATILE = ("formula", "updated_at", "updated_by")    # 会自己变的列：照常展示，不算变化
PEOPLE = ("user", "created_by", "updated_by")


def resolve(url: str) -> dict:
    """链接 → 配置里的一项。顺便真的读一次，读不了就当场报错。"""
    if not re.match(r"https://[\w.-]+\.(?:feishu\.cn|larksuite\.com|larkoffice\.com)/(?:wiki|base)/\w+", url):
        raise ValueError("这不像飞书多维表格的链接，路径应该是 /base/… 或 /wiki/…")

    d, q = need(["base", "+url-resolve", "--url", url], "解析链接"), dict(re.findall(r"[?&](table|view)=(\w+)", url))
    table, view = d.get("table_id") or q.get("table") or "", d.get("view_id") or q.get("view") or ""
    if not d.get("base_token") or not table.startswith("tbl"):
        raise ValueError("链接没有指向具体的数据表：请在飞书里点开那张表，再复制地址栏的链接")
    t = {"base_token": d["base_token"], "table_id": table, "view_id": view, "url": url.split("?")[0] + f"?table={table}" + (f"&view={view}" if view else "")}
    info = need(["base", "+table-get", *_at(t)], "读表信息").get("table") or {}
    need(["base", "+record-list", *_at(t), *_view(t), "--format", "json", "--limit", "1"], "读表")
    return {"name": " / ".join(x for x in (d.get("title"), info.get("name")) if x) or table, "primary": info.get("primary_field") or "", **t}


def _at(t: dict) -> list[str]:
    return ["--base-token", t["base_token"], "--table-id", t["table_id"]]


def _view(t: dict) -> list[str]:
    return ["--view-id", t["view_id"]] if t.get("view_id") else []


def _text(v) -> str:
    """单元格 → 一段文字：人、群、附件取名字，多个值用顿号连。"""
    if v is None or v is False:
        return ""
    if v is True:
        return "是"
    if isinstance(v, list):
        return "、".join(x for x in map(_text, v) if x)
    if isinstance(v, dict):
        return str(next((v[k] for k in ("name", "text", "full_address", "link", "id") if v.get(k)), "") or "、".join(f"{k} {x}" for k, x in v.items() if x is not None))
    s = str(v).strip()
    if m := re.fullmatch(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)(?::\d\d(?:\.\d+)?)?(?:[+-]\d\d:\d\d|Z)?", s):
        return m[1] if m[2] == "00:00" else f"{m[1]} {m[2]}"
    return s


def _rows(d: dict, t: dict, me: str) -> tuple[dict[str, dict], dict[str, str]]:
    """返回的列矩阵 → {记录 id: {"标题", "我在", "值"}}，以及 {列名: 类型}。标题取主字段，看不到主字段时取第一列。"""
    names, ids = d.get("fields") or [], d.get("field_id_list") or []
    types = d.get("field_type_list") or [""] * len(names)
    head, gone, out = ids.index(t["primary"]) if t.get("primary") in ids else 0, set(d.get("record_not_found") or []), {}
    for rid, row in zip(d.get("record_id_list") or [], d.get("data") or []):
        if rid in gone:
            continue
        cells = {n: mask(n, _text(v)) for n, v in zip(names, row)}
        out[rid] = {"标题": clip(" ".join(cells.get(names[head], "").split()), 80) if names else "", "值": {n: v for n, v in cells.items() if v},
                    "我在": [n for n, ty, v in zip(names, types, row) if ty in PEOPLE and any(isinstance(x, dict) and x.get("id") == me for x in (v if isinstance(v, list) else [v]))]}
        out[rid]["标题"] = out[rid]["标题"] or "（无标题）"
    return out, dict(zip(names, types))


def read(ctx: Ctx, t: dict, me: str) -> tuple[dict[str, dict], dict[str, str], bool]:
    """返回（记录, 列, 是否读全了）。"""
    rows, cols, offset = {}, {}, 0
    while True:
        d = ctx.need(["base", "+record-list", *_at(t), *_view(t), "--format", "json", "--limit", str(PAGE), "--offset", str(offset)], f"读「{t['name']}」")
        got, cols = _rows(d, t, me)
        rows |= got
        n = len(d.get("record_id_list") or [])
        offset += n
        if not d.get("has_more") or not n:
            return rows, cols, True
        if offset >= tables.MAX_ROWS:
            return rows, cols, False


def diff(a: dict, b: dict, cols: list[str]) -> list[str]:
    return [f"{c}：{change(a['值'].get(c), b['值'].get(c))}" for c in cols if a["值"].get(c) != b["值"].get(c)]


class FeishuBase(TableSource):
    name, title = "feishu_base", "飞书多维表格"
    desc = "你指定的多维表格，只读，看现有记录和上次以来的变化"
    material = ("- 飞书多维表格/：用户指定的飞书多维表格，每张表一份：先列上次以来的变化，再列现有记录。表的用途没有说明，从表名、列名和内容判断；判断不了就只当背景，不要猜。"
                "表里的记录不一定和用户本人有关，标了「你在…」的表示用户出现在那一列；状态和日期可能没有及时更新，不要只凭一个过去的日期下结论。"
                "它和「看板现有卡片.json」无关，记录 id 不能当卡片 id 用。引用时写「表名 + 记录标题」并带记录链接，放进 self 时「来源」填「其他」")
    scopes = ("base:app:read", "base:table:read", "base:field:read", "base:record:read", "base:record:retrieve", "base:view:read", "wiki:node:retrieve")
    timeout = 600

    def one(self, ctx: Ctx, t: dict) -> tuple[str, int, int]:
        key, me = f"{t['table_id']}_{t.get('view_id') or 'all'}", ctx.me()
        old, (rows, cols, full) = self.last(key), read(ctx, t, me)
        head = lambda rid, x: f"{x['标题']}" + (f"（你在「{'、'.join(x['我在'])}」）" if x["我在"] else "") + f" [打开]({t['url']}&record={rid})"
        out = [f"# {t['name']}", f"[原表]({t['url']})，读取范围：{'链接里的视图' if t.get('view_id') else '整张表'}，{len(rows)} 条" + ("" if full else f"（只读了前 {tables.MAX_ROWS} 条）"), ""]
        blocks: list[str] = []
        if not old:
            out += ["## 变化", "第一次读这张表，没有上次可比；下面都是现状，不要当成新变化。"]
        else:
            out.append(f"## 变化（{datetime.fromisoformat(old['at']):%m-%d %H:%M} 以来）")
            # 只比两次都有的列：加列、删列、改列名不该让每条记录都算变化
            same = [c for c, ty in cols.items() if c in old["cols"] and ty not in VOLATILE]
            for label, xs in (("新增的列", [c for c in cols if c not in old["cols"]]), ("不再有的列", [c for c in old["cols"] if c not in cols])):
                if xs:
                    out.append(f"{label}：{'、'.join(xs)}")
            whole = full and old["full"]              # 没读全时，分不清是新增、移走还是只是没读到
            if not whole:
                out.append("记录太多没有读全，这里只比两次都读到的，看不出新增和移走的。")
            for rid, x in rows.items():
                if rid in old["rows"]:
                    if ds := diff(old["rows"][rid], x, same):
                        blocks.append(f"- {head(rid, x)}\n" + "\n".join(f"  · {s}" for s in ds))
                elif whole:
                    blocks.append(f"- {head(rid, x)}：新出现")
            left = [r for r in old["rows"] if r not in rows] if whole else []
            now, deleted = self._lookup(ctx, t, left[:LOOKUP], me)
            for rid in left:
                x = old["rows"][rid]
                blocks.append(f"- {head(rid, x)}：" + ("已从表里删除" if rid in deleted else "不在读取范围内了")
                              + "".join(f"\n  · {s}" for s in (diff(x, now[rid], same) if rid in now else [])))
            out += fit(blocks, tables.DIFF_CHARS, "条变化") or ["记录没有变化。"]
        body = [f"### {head(rid, x)}\n" + "\n".join(f"- {c}：{clip(v, CELL)}" for c, v in x["值"].items()) + "\n" for rid, x in rows.items()]
        out += ["", "## 现有记录", *fit(body, tables.ROWS_CHARS, "条记录")]
        self.keep(ctx, key, {"full": full, "cols": list(cols), "rows": rows})
        return "\n".join(out), len(rows), len(blocks)

    @staticmethod
    def _lookup(ctx: Ctx, t: dict, ids: list[str], me: str) -> tuple[dict[str, dict], set[str]]:
        """不在范围内的记录现在是什么样：（还在表里的, 已删除的）。查不到就都不说。"""
        if not ids:
            return {}, set()
        out = ctx.lark(["base", "+record-get", *_at(t), "--format", "json", *(a for r in ids for a in ("--record-id", r))])
        d = (out.get("data") or {}) if out.get("ok") else {}
        return _rows(d, t, me)[0], set(d.get("record_not_found") or [])
