from .base import Ctx, Source
from .commands import Commands
from .feishu_agenda import FeishuAgenda
from .feishu_base import FeishuBase
from .feishu_chat import FeishuChat
from .feishu_files import FeishuFiles
from .feishu_mail import FeishuMail
from .feishu_minutes import FeishuMinutes
from .feishu_sheet import FeishuSheet
from .local import AgentMemory, AgentSessions, LocalRepos

BUILTIN: list[Source] = [FeishuChat(), FeishuFiles(), FeishuMinutes(), FeishuAgenda(), FeishuMail(), FeishuBase(), FeishuSheet(), LocalRepos(), AgentSessions(), AgentMemory(), Commands()]


def options(cfg: dict, s: Source) -> dict:
    return cfg["sources"].get(s.name) or {}


def enabled(cfg: dict) -> list[Source]:
    """按依赖顺序返回已启用的来源；没在配置里提到的按默认开关。"""
    return [s for s in BUILTIN if options(cfg, s).get("enabled", s.default)]
