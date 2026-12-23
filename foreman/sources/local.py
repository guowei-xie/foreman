"""本机来源：代码仓库、Agent 会话、Agent 记忆。"""
from __future__ import annotations

import re
import tempfile
from datetime import timedelta
from pathlib import Path

from .. import config
from .base import Ctx, Source, git


def enc(p) -> str:
    """Claude 存会话时把项目路径里的符号都换成 -。"""
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


def own(p: Path) -> bool:
    """foreman 自己的会话和临时目录里的会话不算信息源，避免读到自己的输出。"""
    marks = [enc(config.home()), enc(config.home().resolve()), "-private-tmp-", enc(Path(tempfile.gettempdir()).resolve())]
    return any(p.name.lower().startswith(m.lower()) for m in marks)       # Windows 的盘符大小写不固定


def skipper(ctx: Ctx):
    extra = ctx.opts.get("skip", [])
    return lambda p: own(p) or any(s in p.name for s in extra)


class LocalRepos(Source):
    name, title = "local_repos", "本地代码仓库"
    desc = "登记过的仓库的当前状态、最近提交和分支"
    material = "- 本地仓库.md：代码仓库状态"
    timeout = 120

    def collect(self, ctx: Ctx) -> str:
        parts = []
        for r in ctx.cfg["repos"]:
            parts.append(f"# {r['name']}（{r['path']}）\n```\n" + "\n".join(
                f"$ git {' '.join(a)}\n{git(r['path'], *a)[:4000]}" for a in
                (["status", "-sb"], ["log", "--oneline", "-10"], ["worktree", "list"], ["branch", "--sort=-committerdate"])) + "\n```\n")
        if parts:
            ctx.write("本地仓库.md", "\n".join(parts))
        return f"{len(parts)} 个"


class AgentSessions(Source):
    name, title = "agent_sessions", "本机 Agent 会话"
    desc = "近几天你在本机用 Agent 做了什么，用来判断哪些事你已经做了"
    material = "- 本地会话.md：近几天用户在本机 Agent 里做了什么（用户的提问 + Agent 每轮总结）——判断一件事用户是不是已经在做/已经做完的主要依据"

    def collect(self, ctx: Ctx) -> str:
        days = ctx.opts.get("days", 3)
        ss = ctx.agent.history(ctx.now - timedelta(days=days), skipper(ctx))
        ctx.write("本地会话.md", f"# 近 {days} 天用户在本机 Agent 里的会话\n"
                  + "".join(f"\n## {s.project}｜会话 {s.session[:8]}｜{s.start} ~ {s.end}\n{s.text}" for s in ss))
        return f"{len(ss)} 个"


class AgentMemory(Source):
    name, title = "agent_memory", "本机 Agent 记忆"
    desc = "Agent 沉淀的项目进展、待办和偏好"
    material = ("- 本地记忆.md：各项目记忆索引 + 近期改过的记忆全文（里面「待上线/待通知/待走查」是用户手上的遗留，「已上线/已完成」说明做完了）")
    cap = 50_000

    def collect(self, ctx: Ctx) -> str:
        ms = ctx.agent.memories(ctx.now - timedelta(days=ctx.opts.get("days", 7)), skipper(ctx))
        full = "".join(f"\n### {p}/{n}\n{t}" for p, _, fs in ms for n, t in fs)[:self.cap]
        ctx.write("本地记忆.md", "# 本机 Agent 记忆\n" + "".join(f"\n## 记忆索引：{p}\n{i}" for p, i, _ in ms if i.strip())
                  + "\n\n# 近期修改过的记忆全文\n" + full)
        return f"{sum(len(f) for _, _, f in ms)} 份"
