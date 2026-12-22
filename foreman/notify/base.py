from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Note:
    title: str                      # 标题栏：这是什么
    body: str = ""                  # 一句话结论
    sub: str = ""                   # 副标题：哪张卡
    kind: str = "info"              # me 要你处理 / done 交付 / err 出错 / info 简报
    focus: str = ""                 # 高亮块：待你定 / 问题
    how: str = ""                   # 灰色一行：怎么操作
    card: str | None = None         # 有值时主按钮直达这张卡
    sections: list = field(default_factory=list)     # 简报分块 [(标题, [行])]


class Notifier:
    def send(self, note: Note) -> bool:
        """发出去返回 True。失败只记日志，不抛错。"""
        raise NotImplementedError
