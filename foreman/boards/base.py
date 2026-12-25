"""看板接口。字段名和泳道是核心与看板之间的约定；select 字段一律传普通字符串，由适配器转换。"""
from __future__ import annotations

from pathlib import Path

LANE_SUGGEST, LANE_AGENT, LANE_ME, LANE_DONE = "建议", "交给 agent", "等我处理", "完成"
LANES = (LANE_SUGGEST, LANE_AGENT, LANE_ME, LANE_DONE)
P_PLAN, P_REVISE, P_EXEC = "规划中", "修订中", "执行中"
P_REVIEW, P_ASK, P_ERROR, P_TAKEN, P_DELIVERED = "审核 plan", "回答问题", "出错", "人工接管中", "已交付"
WORKING = {P_PLAN, P_REVISE, P_EXEC}
TYPES = ("文档分析", "代码")
PRIORITIES = ("P0", "P1", "P2")
FIELDS = ["标题", "任务说明", "状态", "进度", "优先级", "下一步", "最新进展", "我的反馈", "类型", "依据", "关联", "顺序",
          "搁置/归档", "生成日期", "完成时间", "文件"]


class Board:
    def read(self) -> list[dict]:
        """全部卡片；每张含 id 和 FIELDS（附件除外）。"""
        raise NotImplementedError

    def create(self, rows: list[dict]) -> list[str]:
        raise NotImplementedError

    def update(self, cid: str, fields: dict) -> None:
        raise NotImplementedError

    def upload(self, cid: str, path: Path) -> None:
        raise NotImplementedError

    def host(self, path: Path, name: str, token: str = "") -> dict | None:
        """把产物存成点开就能看的网页，返回 {"token", "url"}；token 是上次返回的，用来覆盖原文件。不支持就返回 None。"""
        return None

    def url(self, cid: str | None = None) -> str:
        raise NotImplementedError
