"""飞书电子表格：用户指定的任意表，只读。不预设有没有表头；行没有固定编号，按内容和上次对应。"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher

from ..util import clip
from . import tables
from .base import Ctx
from .tables import CELL, TableSource, change, fit, mask, need

MAX_SHEETS, MAX_CHARS = 20, 3_000_000                  # 一个文件最多读几个子表；一个子表最多读多少字符
PAIR = 1000                                            # 对不上的行超过这么多，就只和同一行号的比
Row = list                                             # [行号, [单元格…]]，去掉了末尾的空单元格


def resolve(url: str) -> dict:
    """链接 → 配置里的一项。顺便真的读一次，读不了就当场报错。"""
    sheet = m[1] if (m := re.search(r"[?&]sheet=(\w+)", url)) else ""
    info = need(["sheets", "+workbook-info", "--url", url.split("?")[0]], "读表格信息")
    t = {"token": info["token"], "sheet_id": sheet, "url": url.split("?")[0]}
    todo = _pick(info, sheet)
    if not todo:
        raise ValueError("这个表格里没有能读的子表")
    need(["sheets", "+csv-get", "--spreadsheet-token", t["token"], "--sheet-id", todo[0]["sheet_id"], "--range", "A1:A1"], "读表")
    return {"name": " / ".join(x for x in (info.get("title"), todo[0].get("sheet_name") if sheet else "") if x) or t["token"], **t}


def _pick(info: dict, sheet: str) -> list[dict]:
    """要读的子表：指定了就只读那个（隐藏的也读），没指定就读所有没隐藏的。嵌在里面的多维表格等不是普通子表，不读。"""
    grids = [s for s in info.get("sheets") or [] if s.get("resource_type", "sheet") == "sheet"]
    if not sheet:
        return [s for s in grids if not s.get("is_hidden")]
    if not (one := [s for s in grids if s["sheet_id"] == sheet]):
        raise ValueError("链接里的子表不存在，或者不是普通子表")
    return one


def letter(i: int) -> str:
    """0 → A，26 → AA。"""
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def read(ctx: Ctx, token: str, s: dict) -> tuple[list[Row], bool]:
    """返回（非空的行, 是否读全了）。一次返回不完就接着往下读。"""
    out: list[Row] = []
    start, chars, end = 1, 0, min(s.get("row_count") or 0, tables.MAX_ROWS)
    last = letter(max(s.get("column_count") or 1, 1) - 1)
    while start <= end:
        d = ctx.need(["sheets", "+csv-get", "--spreadsheet-token", token, "--sheet-id", s["sheet_id"], "--range", f"A{start}:{last}{end}", "--include-row-prefix=false"],
                     f"读「{s.get('sheet_name')}」")
        text, nums = d.get("annotated_csv") or "", d.get("row_indices") or []
        for n, cells in zip(nums, csv.reader(io.StringIO(text, newline=""), skipinitialspace=True)):
            cells = [c.strip() for c in cells]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                out.append([n, cells])
        chars += len(text)
        if not d.get("has_more"):
            break
        if not nums or chars >= MAX_CHARS:
            return _masked(out), False
        start = nums[-1] + 1
    return _masked(out), (s.get("row_count") or 0) <= tables.MAX_ROWS


def _masked(rows: list[Row]) -> list[Row]:
    head = rows[0][1] if rows else []
    return [[n, [mask(head[i] if k and i < len(head) else "", c) for i, c in enumerate(cells)]] for k, (n, cells) in enumerate(rows)]


def _columns(old: list[Row], new: list[Row]) -> list[tuple[int, int]]:
    """两次之间哪一列对哪一列。中间插了列或删了列时，靠第一行认出来；认错了不如不认，所以要对上更多行才采用。"""
    width = max((len(c) for _, c in old + new), default=0)
    same = [(i, i) for i in range(width)]
    a, b = old[0][1] if old else [], new[0][1] if new else []
    if a == b or not a or not b:
        return same
    pairs = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op in ("equal", "replace"):
            pairs += list(zip(range(i1, i2), range(j1, j2)))
    pairs += [(i, i + len(b) - len(a)) for i in range(len(a), width)]      # 第一行没写到的列，跟着整体移动

    def hits(ps):
        x, y = (Counter(_key(c, [p[k] for p in ps]) for _, c in rows) for k, rows in ((0, old), (1, new)))
        return sum((x & y).values())
    return pairs if hits(pairs) > hits(same) else same


def _key(cells: list[str], cols: list[int]) -> tuple:
    return tuple(cells[i] if 0 <= i < len(cells) else "" for i in cols)


def compare(old: list[Row], new: list[Row]) -> tuple[list[tuple[int, int]], list[tuple[Row, Row]], list[Row], list[Row]]:
    """返回（列的对应, 改动的行（旧, 新）, 新增的行, 去掉的行）。内容相同的行先对上，不管挪到了哪里。"""
    cols = _columns(old, new)
    ka, kb = [_key(c, [i for i, _ in cols]) for _, c in old], [_key(c, [j for _, j in cols]) for _, c in new]
    spare = defaultdict(list)
    for i, k in enumerate(ka):
        spare[k].append(i)
    left_new = []
    for j, k in enumerate(kb):
        if spare[k]:
            spare[k].pop(0)
        else:
            left_new.append(j)
    left_old = sorted(i for xs in spare.values() for i in xs)

    # 剩下的按「有多少单元格一样」配对，至少一半一样才算同一行改过
    size = lambda k: sum(1 for v in k if v)
    alike = lambda i, j: sum(1 for x, y in zip(ka[i], kb[j]) if x and x == y)
    if max(len(left_old), len(left_new)) <= PAIR:
        where = defaultdict(list)
        for i in left_old:
            for c, v in enumerate(ka[i]):
                if v:
                    where[c, v].append(i)
        maybe = {(i, j) for j in left_new for c, v in enumerate(kb[j]) if v for i in sorted(where.get((c, v), ()), key=lambda i: abs(old[i][0] - new[j][0]))[:20]}
    else:
        at = {old[i][0]: i for i in left_old}
        maybe = {(at[new[j][0]], j) for j in left_new if new[j][0] in at}
    scored = [(alike(i, j), -abs(old[i][0] - new[j][0]), i, j) for i, j in maybe]
    pair, used = {}, set()
    for n, _, i, j in sorted(scored, key=lambda x: (-x[0], -x[1], x[2], x[3])):
        if j not in pair and i not in used and n * 2 >= max(size(ka[i]), size(kb[j])):
            pair[j] = i
            used.add(i)
    return cols, [(old[pair[j]], new[j]) for j in left_new if j in pair], [new[j] for j in left_new if j not in pair and size(kb[j])], [old[i] for i in left_old if i not in used and size(ka[i])]


def _line(cells: list[str]) -> str:
    return " | ".join(clip(" ".join(c.split()), CELL) for c in cells)


def _brief(cells: list[str]) -> str:
    return clip(" | ".join([" ".join(c.split()) for c in cells if c][:3]), 80)


class FeishuSheet(TableSource):
    name, title = "feishu_sheet", "飞书电子表格"
    unit = "行"
    desc = "你指定的电子表格，只读，看现有内容和上次以来的变化"
    material = ("- 飞书电子表格/：用户指定的飞书电子表格，每个文件一份，按子表列出上次以来的变化和现有内容。每行是「第 N 行：各列的值」，用 | 隔开，空的就是没填；"
                "第一行不一定是表头，也可能是标题、合并单元格或直接是数据，一个子表里还可能有好几块表，要自己看清楚。表的用途没有说明，从表名和内容判断；判断不了就只当背景，不要猜。"
                "表里的内容不一定和用户本人有关，也可能没有及时更新，不要只凭一个过去的日期下结论。引用时写「表名 + 子表 + 第几行」并带链接，放进 self 时「来源」填「其他」")
    scopes = ("sheets:spreadsheet:read", "sheets:spreadsheet.meta:read", "wiki:node:retrieve")
    timeout = 900

    def one(self, ctx: Ctx, t: dict) -> tuple[str, int, int]:
        key = f"{t['token']}_{t.get('sheet_id') or 'all'}"
        old = self.last(key)
        info = ctx.need(["sheets", "+workbook-info", "--spreadsheet-token", t["token"]], f"读「{t['name']}」")
        found = _pick(info, t.get("sheet_id") or "")
        todo, was = found[:MAX_SHEETS], (old or {}).get("sheets") or {}
        out = [f"# {t['name']}", f"[原表]({t['url']})，读取范围：{'链接里的子表' if t.get('sheet_id') else '所有没隐藏的子表'}，{len(todo)} 个子表"
               + (f"（共 {len(found)} 个，只读了前面的）" if len(found) > len(todo) else "")]
        out.append("第一次读这个表格，没有上次可比；下面都是现状，不要当成新变化。" if not old else f"变化都是 {datetime.fromisoformat(old['at']):%m-%d %H:%M} 以来的。")
        if old and (gone := [v["name"] for k, v in was.items() if k not in {s["sheet_id"] for s in found}]):
            out.append(f"不再有或被隐藏的子表：{'、'.join(gone)}")
        now, total, moved, room, spare = {}, 0, len(gone) if old else 0, tables.ROWS_CHARS, tables.DIFF_CHARS
        for k, s in enumerate(todo):
            sid, name = s["sheet_id"], s.get("sheet_name") or s["sheet_id"]
            rows, full = read(ctx, t["token"], s)
            now[sid], total = {"name": name, "full": full, "rows": rows}, total + len(rows)
            url = f"{t['url']}?sheet={sid}"
            out += ["", f"## {name}", f"[打开]({url})，{len(rows)} 行有内容" + ("" if full else "（太大，没有读全）")]
            if old:
                notes, blocks = self._changes(was.get(sid), now[sid], url)
                part = fit(blocks, spare // (len(todo) - k), "处变化")
                spare, moved = spare - sum(map(len, part)), moved + len(blocks)
                out += ["### 变化", *(notes + part or ["没有变化。"])]
            part = fit([f"第 {n} 行：{_line(c)}" for n, c in rows], room // (len(todo) - k), "行")      # 小子表用不完的篇幅留给后面的
            room -= sum(map(len, part))
            out += ["### 现有内容", *(part or ["（空）"])]
        self.keep(ctx, key, {"sheets": now})
        return "\n".join(out), total, moved

    @staticmethod
    def _changes(a: dict | None, b: dict, url: str) -> tuple[list[str], list[str]]:
        """（说明, 逐处变化）。"""
        if not a:
            return ["这个子表是新出现的，下面都是它的现状。"], []
        notes, blocks = [f"子表改名：{a['name']} → {b['name']}"] if a["name"] != b["name"] else [], []
        cols, changed, added, removed = compare(a["rows"], b["rows"])
        head_a, head_b = (x["rows"][0][1] if x["rows"] else [] for x in (a, b))
        label = lambda j, head: f"{letter(j)} 列" + (f"「{clip(' '.join(head[j].split()), 30)}」" if j < len(head) and head[j] else "")
        for text, xs, head in (("新增的列", set(range(len(head_b))) - {j for _, j in cols}, head_b), ("不再有的列", set(range(len(head_a))) - {i for i, _ in cols}, head_a)):
            if xs:
                notes.append(f"{text}：{'、'.join(label(i, head) for i in sorted(xs))}")
        get = lambda c, i: c[i] if 0 <= i < len(c) else ""
        for (_, x), (n, y) in changed:
            ds = [f"  · {label(j, head_b)}：{change(get(x, i), get(y, j))}" for i, j in cols if get(x, i) != get(y, j)]
            blocks.append(f"- 第 {n} 行（{_brief(y)}） [打开]({url}&range=A{n})\n" + "\n".join(ds))
        if a["full"] and b["full"]:
            blocks += [f"- 新增第 {n} 行：{_line(c)} [打开]({url}&range=A{n})" for n, c in added] + [f"- 去掉了原来的第 {n} 行：{_line(c)}" for n, c in removed]
        else:                                          # 没读全时，分不清是新增、去掉还是只是没读到
            notes.append("内容太多没有读全，这里只列改动，看不出新增和去掉的行。")
        return notes, blocks
