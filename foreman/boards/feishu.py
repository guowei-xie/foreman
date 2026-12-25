"""飞书多维表格看板。"""
from __future__ import annotations

import json
from pathlib import Path

from .. import lark
from ..util import text_of
from .base import FIELDS, LANES, PRIORITIES, TYPES, Board
from . import base as b
from . import drive

OLD_SHELVE = "收起"                # 「搁置/归档」在 0.6 及更早的名字
SELECTS = ("状态", "进度", "优先级", "类型")
READ = [f for f in FIELDS if f != "文件"]


def _opts(*pairs: tuple[str, str]) -> list[dict]:
    return [{"name": n, "hue": h, "lightness": "Lighter"} for n, h in pairs]


PROGRESS = _opts((b.P_PLAN, "Purple"), (b.P_REVISE, "Purple"), (b.P_EXEC, "Turquoise"), (b.P_REVIEW, "Orange"), (b.P_ASK, "Yellow"),
                 (b.P_ERROR, "Red"), (b.P_TAKEN, "Blue"), (b.P_DELIVERED, "Green"))


def _text(name: str, desc: str) -> dict:
    return {"name": name, "type": "text", "description": desc}


SHELVE = {"name": "搁置/归档", "type": "checkbox",
          "description": "不想再看到这张卡就勾上。在「完成」勾 = 归档；在其他泳道勾 = 搁置，有人追问会自动放回"}
SCHEMA = [
    _text("标题", "要做什么：给/帮 某人 + 动词 + 产出（≤20 字）"),
    {"name": "状态", "type": "select", "multiple": False, "default_value": [LANES[0]],
     "options": _opts(*zip(LANES, ("Gray", "Blue", "Orange", "Green")))},
    {"name": "进度", "type": "select", "multiple": False, "options": PROGRESS,
     "description": "agent 自动写：在「交给 agent」里表示它在做什么，在「等我处理」里表示要你做什么"},
    {"name": "优先级", "type": "select", "multiple": False, "options": _opts(*zip(PRIORITIES, ("Orange", "Wathet", "Yellow")))},
    _text("下一步", "一句话：该你做什么（建议泳道里是「为什么现在值得做」）"),
    _text("最新进展", "agent 写给你的最新内容：plan 摘要 / 要问你的问题 / 产物摘要与链接 / 出错原因"),
    _text("我的反馈", "写完后把卡片拖到「交给 agent」才生效：建议里 plan 已备好时=带着它直接执行；审核 plan 时=按意见改；回答问题时=带着回答继续；完成后=按意见返工"),
    _text("任务说明", "要 agent 做什么、产出是什么（完整描述）"),
    {"name": "类型", "type": "select", "multiple": False, "options": _opts(*zip(TYPES, ("Orange", "Gray")))},
    _text("依据", "来自哪条消息 / 会议 / 日程，带链接"),
    {"name": "文件", "type": "attachment", "description": "各版 plan 与产物"},
    _text("关联", "调度盘点自动写：依赖哪张卡、给哪张卡供输入、疑似重复"),
    {"name": "顺序", "type": "number", "description": "调度盘点给「建议」泳道排的先后，1 最先；看板按它排序"},
    SHELVE,
    {"name": "生成日期", "type": "datetime", "style": {"format": "yyyy/MM/dd"}},
    {"name": "完成时间", "type": "datetime", "style": {"format": "yyyy/MM/dd"}, "description": "自动填，用于满 7 天后归档"},
]
SCOPES = ("base:app:create base:app:read base:table:create base:table:read base:field:create base:field:read base:field:update "
          "base:view:read base:view:write_only base:record:create base:record:read base:record:retrieve base:record:update "
          "docs:document.media:upload auth:user.id:read contact:user.basic_profile:readonly offline_access").split()


def need(out: dict, what: str) -> dict:
    if not out.get("ok"):
        raise RuntimeError(f"{what}失败：{out.get('error')}")
    return out.get("data") or {}


class FeishuBoard(Board):
    def __init__(self, cfg: dict):
        self.cfg = cfg["board"]
        if not self.cfg.get("table_id"):
            raise RuntimeError("还没有建看板，请先运行 /foreman:setup")
        self.at = ["--base-token", self.cfg["base_token"], "--table-id", self.cfg["table_id"]]

    def read(self) -> list[dict]:
        cards, offset = [], 0
        while True:
            args = ["base", "+record-list", *self.at, "--format", "json", "--limit", "200", "--offset", str(offset)]
            for f in READ:
                args += ["--field-id", f]
            d = need(lark.call(args), "读看板")
            if SHELVE["name"] not in d["fields"]:      # 少了列飞书不报错；不拦住的话，搁置过的卡会全部冒出来
                if not self.upgrade():
                    raise RuntimeError(f"看板里没有「{SHELVE['name']}」这一列，可能被改名或删掉了，请改回来")
                return self.read()
            for cid, row in zip(d["record_id_list"], d["data"]):   # 返回的是列矩阵
                c = dict(zip(d["fields"], row), id=cid)
                for k in SELECTS:
                    v = c.get(k)
                    c[k] = (v[0] if v else None) if isinstance(v, list) else v
                for k in ("标题", "任务说明", "下一步", "最新进展", "我的反馈", "依据", "关联"):
                    c[k] = text_of(c.get(k))
                c["搁置/归档"] = c.get("搁置/归档") is True
                cards.append(c)
            offset += len(d["record_id_list"])
            if not d.get("has_more") or not d["record_id_list"]:
                return cards

    @staticmethod
    def _cell(k: str, v):
        return [v] if k in SELECTS and v is not None else v

    def create(self, rows: list[dict]) -> list[str]:
        cols = list(dict.fromkeys(k for r in rows for k in r))
        body = {"fields": cols, "rows": [[self._cell(k, r.get(k)) for k in cols] for r in rows]}
        d = need(lark.call(["base", "+record-batch-create", *self.at, "--json", json.dumps(body, ensure_ascii=False)]), "写入新建议")
        return d.get("record_id_list", [])           # 与写入顺序一致

    def update(self, cid: str, fields: dict) -> None:
        body = {"update_records": {cid: {k: self._cell(k, v) for k, v in fields.items()}}}
        need(lark.call(["base", "+record-batch-update", *self.at, "--json", json.dumps(body, ensure_ascii=False)]), "写看板")

    def upload(self, cid: str, path: Path) -> None:
        # lark-cli 只接受当前目录下的相对路径
        need(lark.call(["base", "+record-upload-attachment", *self.at, "--record-id", cid, "--field-id", "文件", "--file", path.name],
                       cwd=path.parent), "上传附件")

    def host(self, path: Path, name: str, token: str = "") -> dict:
        return drive.put(path, name, token)

    def url(self, cid: str | None = None) -> str:
        return self.cfg["url"] + (f"&record={cid}" if cid else "")

    def upgrade(self) -> bool:
        """老看板的「收起」改名成「搁置/归档」，并放到看板卡片的标题下面。改名放最后：中途失败，下次会从头再来。"""
        d = need(lark.call(["base", "+field-list", *self.at, "--format", "json"]), "读字段")
        ids = {f["name"]: f["id"] for f in d.get("fields") or d.get("items") or []}
        if SHELVE["name"] in ids:                      # 另一个后台进程刚改完
            return True
        if OLD_SHELVE not in ids:
            return False
        views = need(lark.call(["base", "+view-list", *self.at, "--format", "json"]), "读视图").get("views", [])
        for v in views:
            if v["name"] == VIEWS[0][0] and v["type"] == "kanban":
                at = [*self.at, "--view-id", v["id"]]
                show = need(lark.call(["base", "+view-get-visible-fields", *at, "--format", "json"]), "读卡片显示项")["visible_fields"]
                if OLD_SHELVE not in show:
                    body = {"visible_fields": [*show[:1], OLD_SHELVE, *show[1:]]}
                    need(lark.call(["base", "+view-set-visible-fields", *at, "--json", json.dumps(body, ensure_ascii=False)]), "设置卡片显示项")
        need(lark.call(["base", "+field-update", *self.at, "--field-id", ids[OLD_SHELVE], "--yes",
                        "--json", json.dumps(SHELVE, ensure_ascii=False)]), f"把「{OLD_SHELVE}」改名")
        return True

    def ensure_options(self) -> list[str]:
        """老看板缺「人工接管中」等选项时补上；已有选项原样保留。"""
        d = need(lark.call(["base", "+field-list", *self.at, "--format", "json"]), "读字段")
        f = next((x for x in d.get("fields") or d.get("items") or [] if x.get("name") == "进度"), None)
        if not f:
            raise RuntimeError("看板里没有「进度」字段，不是 foreman 看板")
        have = {o["name"] for o in f["options"]}
        add = [o for o in PROGRESS if o["name"] not in have]
        if add:
            keep = {k: v for k, v in f.items() if k in ("name", "type", "multiple", "description", "default_value") and v is not None}
            need(lark.call(["base", "+field-update", *self.at, "--field-id", "进度", "--yes",
                            "--json", json.dumps({**keep, "options": f["options"] + add}, ensure_ascii=False)]), "补「进度」选项")
        return [o["name"] for o in add]


ACTIVE = {"logic": "and", "conditions": [["搁置/归档", "==", False]]}
VIEWS = [
    ("看板", "kanban", {"group": {"group_config": [{"field": "状态", "desc": False}]},
                      "sort": {"sort_config": [{"field": "顺序", "desc": False}]}, "filter": ACTIVE,
                      "visible-fields": {"visible_fields": ["标题", "搁置/归档", "进度", "优先级", "下一步", "关联", "顺序"]}}),
    ("已搁置", "grid", {"filter": {"logic": "and", "conditions": [["搁置/归档", "==", True], ["状态", "disjoint", ["完成"]]]}}),
    ("已归档", "grid", {"filter": {"logic": "and", "conditions": [["搁置/归档", "==", True], ["状态", "intersects", ["完成"]]]}}),
]


def _find(obj, *keys):
    """在嵌套返回里找第一个指定键（不同版本的 lark-cli 包装层级不同）。"""
    if isinstance(obj, dict):
        for k in keys:
            if isinstance(obj.get(k), str):
                return obj[k]
    for v in obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else []:
        if (r := _find(v, *keys)):
            return r
    return None


def provision(name: str, saved: dict, save) -> dict:
    """建多维表格 + 表 + 视图。每完成一步就 save，中断后重跑会接着做，不会建出第二个库。"""
    cfg = dict(saved)
    if not cfg.get("base_token"):
        # 不用 +base-create：它会预检删表权限，没开通就直接报错
        d = need(lark.call(["api", "POST", "/open-apis/base/v3/bases",
                            "--data", json.dumps({"name": name, "time_zone": "Asia/Shanghai"}, ensure_ascii=False)]), "建多维表格")
        cfg["base_token"] = _find(d, "base_token", "app_token", "token")
        cfg["base_url"] = _find(d, "url")
        if not cfg["base_token"]:
            raise RuntimeError(f"建多维表格后没拿到 token：{str(d)[:200]}")
        save(cfg)
    at = ["--base-token", cfg["base_token"]]
    if not cfg.get("table_id"):
        d = need(lark.call(["base", "+table-create", *at, "--name", "建议看板", "--fields", json.dumps(SCHEMA, ensure_ascii=False)]), "建表")
        cfg["table_id"] = _find(d, "table_id") or _find(d.get("table") or d, "id")
        if not cfg["table_id"]:
            raise RuntimeError(f"建表后没拿到 ID：{str(d)[:200]}")
        save(cfg)
    else:
        FeishuBoard({"board": cfg}).upgrade()         # 下面的视图筛选用的是新名字
    at += ["--table-id", cfg["table_id"]]
    have = {v["name"]: v["id"] for v in need(lark.call(["base", "+view-list", *at, "--format", "json"]), "读视图").get("views", [])}
    for vname, typ, conf in VIEWS:
        if vname not in have:
            need(lark.call(["base", "+view-create", *at, "--json", json.dumps({"name": vname, "type": typ}, ensure_ascii=False)]), f"建视图「{vname}」")
        for k, v in conf.items():
            need(lark.call(["base", f"+view-set-{k}", *at, "--view-id", vname, "--json", json.dumps(v, ensure_ascii=False)]), f"设置视图「{vname}」")
    views = {v["name"]: v["id"] for v in need(lark.call(["base", "+view-list", *at, "--format", "json"]), "读视图").get("views", [])}
    if not cfg.get("base_url"):
        cfg["base_url"] = _find(need(lark.call(["base", "+base-get", "--base-token", cfg["base_token"]]), "读多维表格"), "url")
    cfg["url"] = f"{cfg['base_url'].split('?')[0]}?table={cfg['table_id']}&view={views['看板']}"
    save(cfg)
    return cfg
