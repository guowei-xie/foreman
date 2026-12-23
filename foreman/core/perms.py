"""各阶段放行哪些操作。只描述能力，具体参数由 Agent 适配器翻译。"""
from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

from .. import config
from ..agents.base import Caps
from ..prompts import fill

LARK_READ = {
    "im": "+chat-messages-list +chat-list +chat-search +chat-members-list +messages-mget +messages-search "
          "+threads-messages-list +messages-resources-download",
    "docs": "+fetch +search +media-download +media-preview",
    "drive": "+search +inspect +list-comments +list-replies +download",
    "minutes": "+search +detail +summary +todo",
    "vc": "+search +detail",
    "note": "+detail +transcript",
    "calendar": "+agenda +get +search-event",
    "task": "+get-my-tasks +get-related-tasks +search",
    "sheets": "+workbook-info +sheet-info +csv-get +cells-get +cells-search +table-get",
    "base": "+url-resolve +base-get +table-list +table-get +field-list +view-list +record-list +record-get +record-search +data-query",
    "wiki": "+node-get +node-list +space-list",
    "contact": "+get-user +search-user",
}
SHELL_READ = "ls cat head tail wc grep rg jq cut sort uniq date pwd stat".split()
GIT_READ = ["status", "log", "diff", "show", "blame", "grep", "ls-files", "worktree list", "branch --list"]
DENY = ["lark-cli api", "lark-cli auth", "lark-cli config", "lark-cli mail", "lark-cli approval",
        "lark-cli im +messages-send", "lark-cli im +messages-reply", "lark-cli im +messages-edit", "lark-cli im +chat-create",
        "lark-cli im +chat-update", "lark-cli drive +member-add", "lark-cli drive +delete", "lark-cli drive +add-comment",
        "lark-cli wiki +member-add", "git push", "git merge", "docker", "launchctl", "schtasks"]


def sh(p) -> str:
    """写进 bash 命令里的路径：Windows 上反斜杠会被吃掉，一律用正斜杠；有空格等符号才加引号。"""
    s = Path(p).as_posix()
    return f'"{s}"' if re.search(r"[\s()&;'$]", s) else s


def spellings(p) -> list[str]:
    """权限清单逐字匹配命令，带引号的路径两种引号都要放行。"""
    s = sh(p)
    return [s, f"'{s[1:-1]}'"] if s.startswith('"') and "'" not in s else [s]


def launcher() -> str:
    return sh(config.home() / "bin" / "foreman")


def worktree(repo: dict, cid: str) -> Path:
    """代码类卡片固定用的目录；写权限只给到这里，不给主仓库。"""
    p = Path(repo["path"])
    return p.parent / f"{p.name}-foreman-{cid}"


def repo_dirs(cfg: dict) -> list[Path]:
    """登记的仓库，以及同级的 worktree（目录名以仓库名开头）。"""
    out = []
    for r in cfg["repos"]:
        p = Path(r["path"])
        out += [p, *sorted(d for d in p.parent.glob(p.name + "-*") if d.is_dir())]
    return out


def plan_caps(cfg: dict) -> Caps:
    dirs = repo_dirs(cfg)
    return Caps(web=True, deny=DENY, read_dirs=dirs, commands=[
        *(c["command"] for c in cfg["readonly_commands"]), *SHELL_READ,
        *(f"lark-cli {d} {v}" for d, vs in LARK_READ.items() for v in vs.split()),
        *(f"git {c}" for c in GIT_READ), *(f"git -C {p} {c}" for d in dirs for p in spellings(d) for c in GIT_READ)])


def exec_caps(cfg: dict, cid: str, work: Path, is_code: bool, docs: list[str]) -> Caps:
    """docs：这张卡自己建过的飞书文档 token，返工时只允许改这几篇。"""
    c = plan_caps(cfg)
    c.write_dirs = [work]
    c.commands += [*(["python", "py"] if sys.platform == "win32" else []), "python3", "lark-cli docs +create", *(f"lark-cli docs +update --doc {d}" for d in docs)]
    for r in cfg["repos"] if is_code else []:
        wt = worktree(r, cid)
        c.write_dirs.append(wt)
        c.commands += [f"git -C {repo} worktree add {b}{w}" for repo, w in zip(spellings(r["path"]), spellings(wt)) for b in ("", f"-b foreman/{cid} ")]
        c.commands += [f"git -C {w} {g}" for w in spellings(wt) for g in [*GIT_READ, "add", "commit"]]
        if r.get("test"):
            c.commands.append(f"{launcher()} test {sh(wt)}")
    return c


def boundary(cfg: dict) -> str:
    names = "、".join(r["name"] for r in cfg["repos"])
    extra = "".join(f"- {c.get('desc') or '自己登记的只读命令'}：{c['command']}\n" for c in cfg["readonly_commands"])
    return fill("boundary", code_rule=(f"代码类任务只能在登记的仓库（{names}）新开 worktree + 新分支里改，只在本地提交，禁止 push / merge。" if names
                                       else "没有登记代码仓库，不改任何代码。"),
                lark="；".join(f"{d} {vs}" for d, vs in LARK_READ.items()), git=" / ".join(GIT_READ), extra=extra,
                shell=" ".join(SHELL_READ), repo_dirs="和登记的仓库" if names else "")


def code_guide(cfg: dict, cid: str) -> str:
    rows = []
    for r in cfg["repos"]:
        wt = sh(worktree(r, cid))
        rows.append(f"- {r['name']}：先用 git -C {sh(r['path'])} worktree add -b foreman/{cid} {wt} {r['base']} 新开 worktree + 新分支，只在 {wt} 里改；"
                    f"之后的 git 命令都写成 git -C {wt} …；" + (f"跑测试用 {launcher()} test {wt} [额外参数]" if r.get("test") else "这个仓库没有登记测试命令"))
    return "\n代码改动的做法（只动任务涉及的仓库）：\n" + "\n".join(rows) + "\n完成后本地提交，产物.html 里写清仓库、分支名、提交号、测试结果。\n"


def run_test(cfg: dict, target: str, extra: list[str]) -> int:
    """只在 foreman 自己开的 worktree 里跑登记过的测试命令。"""
    import subprocess

    from .. import osal
    t = Path(target).resolve()
    for r in cfg["repos"]:
        p = Path(r["path"]).resolve()
        if r.get("test") and t.parent == p.parent and t.name.startswith(p.name + "-foreman-") and t.is_dir():
            print("$", shlex.join([*r["test"], *extra]), file=sys.stderr)
            return subprocess.run(osal.current().argv([*r["test"], *extra]), cwd=t / r.get("test_dir", "")).returncode
    print("只能在 foreman 为卡片开的 worktree 里跑登记过的测试命令", file=sys.stderr)
    return 2
