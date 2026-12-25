from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .. import osal
from ..util import clean_env
from .base import Agent, Caps, LocalSession, Reply

HOME = Path("~/.claude").expanduser()
BUNDLED = [("~/Library/Application Support/Claude/claude-code", "*/*/claude.app/Contents/MacOS/claude"),
           ("$APPDATA/Claude/claude-code", "*/claude.exe"),
           ("$LOCALAPPDATA/Packages", "Claude_*/LocalCache/Roaming/Claude/claude-code/*/claude.exe")]      # 桌面端内置的程序
PLUGIN, MARKET = "foreman@foreman", "foreman"
SESSION_CAP, TOTAL_CAP = 8_000, 50_000       # 单个会话 / 全部会话的字符上限


class Claude(Agent):
    name = "claude"
    enforces_caps = True

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.os = osal.current()

    def binary(self) -> str:
        """优先用命令行版；没装时用桌面端内置的同款程序（路径带版本号，每次取最新）。"""
        if self.cfg.get("claude_bin"):
            return self.cfg["claude_bin"]
        if p := shutil.which("claude"):
            return p
        native = Path("~/.local/bin/claude.exe").expanduser()          # Windows 官方安装的位置，不一定在 PATH 里
        if native.exists():
            return str(native)
        hits = sorted((f for root, pat in BUNDLED for f in Path(os.path.expandvars(root)).expanduser().glob(pat)), key=lambda x: x.stat().st_mtime)
        if hits:
            return str(hits[-1])
        raise RuntimeError("找不到 claude：既没装命令行版，也没找到桌面端内置程序")

    def check(self) -> str:
        return subprocess.run(self.os.argv([self.binary(), "--version"]), capture_output=True, text=True, timeout=60, check=True).stdout.strip()

    # ---------------------------------------------------------------- 更新插件
    def _plugin(self, *args: str, cwd: str | None = None) -> str:
        p = subprocess.run(self.os.argv([self.binary(), "plugin", *args]), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=180, env={**clean_env(), "GIT_TERMINAL_PROMPT": "0"}, cwd=cwd, stdin=subprocess.DEVNULL)
        if p.returncode:
            raise RuntimeError(f"claude plugin {' '.join(args)} 失败：{(p.stderr or p.stdout).strip()[-300:]}")
        return p.stdout

    def _installed(self) -> dict:
        hits = [p for p in json.loads(self._plugin("list", "--json")) if p.get("id") == PLUGIN]
        if not hits:
            raise RuntimeError("Claude Code 里没有装 foreman 插件")
        return min(hits, key=lambda p: p.get("scope") != "user")      # 装了多处时以用户级的为准

    def refresh_plugin(self) -> Path:
        self._plugin("marketplace", "update", MARKET)
        return Path(next(m["installLocation"] for m in json.loads(self._plugin("marketplace", "list", "--json")) if m["name"] == MARKET))

    def update_plugin(self) -> Path:
        p = self._installed()
        self._plugin("update", PLUGIN, "--scope", p.get("scope") or "user", cwd=p.get("projectPath"))
        return Path(self._installed()["installPath"])

    # ---------------------------------------------------------------- 跑一轮
    def _setting(self, key: str) -> str | None:
        """后台会话不加载用户全局设置，模型和推理强度要读出来显式传。"""
        try:
            return json.loads((HOME / "settings.json").read_text("utf-8")).get(key)
        except (OSError, json.JSONDecodeError):
            return None

    @staticmethod
    def tools(caps: Caps) -> list[str]:
        def rule(d) -> str:                           # Windows 上 C:\a 要写成 //c/a，否则规则不生效
            p = Path(d).as_posix()
            return f"//{p[0].lower()}{p[2:]}" if p[1:2] == ":" else f"/{p}"
        w = [f"{t}({rule(d)}/**)" for d in caps.write_dirs for t in ("Write", "Edit")]
        return ["Read", "Glob", "Grep", *(["WebSearch"] if caps.web else []), *w, *(f"Bash({c}:*)" for c in caps.commands)]

    def cmd(self, caps: Caps, *, session: str, resume: str | None = None, name: str | None = None,
            system: str = "") -> list[str]:
        """不加载全局设置和外部连接器，清单外的工具一律拒绝。提示词走标准输入：Windows 的命令行有长度上限。"""
        tools = self.tools(caps)
        c = [self.binary(), "-p", "--output-format", "stream-json", "--verbose", "--setting-sources", "project",
             "--strict-mcp-config", "--permission-mode", "dontAsk", "--tools", ",".join(dict.fromkeys(t.split("(")[0] for t in tools)),
             "--allowedTools", *tools]
        if caps.deny:
            c += ["--disallowedTools", *(f"Bash({d}:*)" for d in caps.deny)]
        for flag, val in (("--model", self.cfg.get("model") or self._setting("model")),
                          ("--effort", self.cfg.get("effort") or self._setting("effortLevel"))):
            if val:
                c += [flag, val]
        if system:
            c += ["--append-system-prompt", system]
        for d in caps.read_dirs:
            if Path(d).is_dir():
                c += ["--add-dir", str(d)]
        if not resume:
            return c + ["--session-id", session] + (["-n", name] if name else [])
        return c + ["--resume", resume] + (["--fork-session", "--session-id", session] if resume != session else [])

    def run(self, prompt, caps, cwd, *, session, resume=None, name=None, system="", timeout=1800, on_start=None) -> Reply:
        # 不让会话把命令放后台：后台任务结束的通知会引出额外回复；也不带上外层会话的标识
        env = {**clean_env(), "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
        cmd = self.cmd(caps, session=session, resume=resume, name=name, system=system)
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace", newline="\n") as ask, \
                tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out, \
                tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
            ask.write(prompt)
            ask.flush()
            ask.seek(0)
            p = subprocess.Popen(self.os.argv(cmd), stdout=out, stderr=err, stdin=ask, cwd=cwd, env=env, **self.os.popen_args())
            if on_start:
                on_start(p.pid)
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                self.os.kill_tree(p.pid)
                p.wait()
                raise RuntimeError(f"会话跑了 {timeout // 60} 分钟还没结束，已停止") from None
            except BaseException:
                self.os.kill_tree(p.pid)
                raise
            out.seek(0), err.seek(0)
            return self.parse(out.read(), err.read(), p.returncode)

    @staticmethod
    def parse(stdout: str, stderr: str, code: int) -> Reply:
        res, texts, calls, done = None, {}, {}, []
        for line in stdout.splitlines():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") == "result":
                res = d
            if d.get("type") not in ("assistant", "user") or d.get("parent_tool_use_id"):
                continue
            msg = d.get("message") or {}
            content = msg.get("content")
            for x in content if isinstance(content, list) else []:
                if x.get("type") == "text" and d["type"] == "assistant":
                    texts[msg.get("id")] = texts.get(msg.get("id"), "") + x["text"]
                elif x.get("type") == "tool_use" and (x.get("input") or {}).get("command"):
                    calls[x["id"]] = str(x["input"]["command"])
                elif x.get("type") == "tool_result" and x.get("tool_use_id") in calls:
                    done.append((calls[x["tool_use_id"]], json.dumps(x.get("content"), ensure_ascii=False)))
        if res is None:
            raise RuntimeError(f"claude 无有效输出（exit={code}）：{stderr[-300:]}")
        if res.get("is_error"):
            raise RuntimeError(f"claude 报错：{str(res.get('result'))[:300]}")
        den = []
        for p in res.get("permission_denials") or []:
            i = p.get("tool_input") or {}
            den.append(f"{p.get('tool_name')} {str(i.get('command') or i.get('file_path') or '')[:200]!r}")
        return Reply(list(texts.values()), res.get("session_id", ""), den, done)

    # ---------------------------------------------------------------- 人工接管
    def occupied(self) -> dict[str, str]:
        """Claude Code 给每个常驻进程登记 ~/.claude/sessions/<pid>.json；核对启动时间，防止残留登记加 pid 复用误判。"""
        out = {}
        for f in (HOME / "sessions").glob("*.json"):
            try:
                d = json.loads(f.read_text("utf-8"))
                pid, start = int(d["pid"]), self.os.started_at(int(d["pid"]))
                same = start is not None and self._same(d, start)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if pid and same:
                out[d.get("sessionId", "")] = "桌面端" if "desktop" in str(d.get("entrypoint")) else "终端"
        return out

    @staticmethod
    def _same(d: dict, start: float) -> bool:
        try:
            booked = datetime.strptime(" ".join(d["procStart"].split()), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
            return abs(start - booked.timestamp()) <= 2
        except (KeyError, ValueError, AttributeError):
            # 没登记进程启动时间、或格式不认识：复用同一个 pid 的新进程，一定晚于会话登记的时间才启动
            return start <= d["startedAt"] / 1000 + 2

    def host(self) -> str:
        return "desktop" if "desktop" in os.environ.get("CLAUDE_CODE_ENTRYPOINT", "") else "terminal"

    def open_session(self, session: str, cwd: Path, where: str) -> str:
        if where == "desktop":
            return "Claude 桌面端" if self.os.open_url(f"claude://resume?session={session}") else ""
        return self.os.open_terminal([self.binary(), "--resume", session], cwd)

    def manual_open(self, session: str, cwd: Path) -> str:
        return f"在 Claude 里输入 /resume {session}，或在终端运行：{self.os.shell_line(['claude', '--resume', session], cwd)}"

    # ---------------------------------------------------------------- 本地会话与记忆（信息源用）
    def history(self, since, skip) -> list[LocalSession]:
        files = [f for f in (HOME / "projects").glob("*/*.jsonl")
                 if not skip(f.parent) and f.stat().st_mtime >= since.timestamp()]
        files.sort(key=lambda f: -f.stat().st_mtime)      # 最近活跃的在前，超限时先丢旧的
        out, total = [], 0
        for f in files:
            if total >= TOTAL_CAP:
                break
            start, text = self._digest(f, since)
            if text:
                out.append(LocalSession(f.parent.name.strip("-"), f.stem, start, f"{datetime.fromtimestamp(f.stat().st_mtime):%m-%d %H:%M}", text))
                total += len(text)
        return out

    @staticmethod
    def _digest(f: Path, since: datetime) -> tuple[str, str]:
        """压成「提问 + 每轮最后的回复」，不要工具调用与中间输出。"""
        out, last, first = [], None, ""
        with f.open(encoding="utf-8", errors="replace") as h:
            for line in h:
                try:
                    d = json.loads(line)
                    at = datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).astimezone()
                except (json.JSONDecodeError, KeyError, ValueError, AttributeError, TypeError):
                    continue
                if at.replace(tzinfo=None) < since:
                    continue
                m = d.get("message") or {}
                c = m.get("content")
                if d.get("type") == "user" and not d.get("isMeta") and isinstance(c, str):
                    if re.match(r"<command|<local-command|<system|This session is being continued", c):
                        continue
                    if last:
                        out.append("Claude：" + last[:800])
                        last = None
                    first = first or f"{at:%m-%d %H:%M}"
                    out.append(f"[{at:%m-%d %H:%M}] 用户：{c[:600]}")
                elif d.get("type") == "assistant" and isinstance(c, list):
                    t = "".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                    last = t if t.strip() else last
        if last:
            out.append("Claude：" + last[:800])
        text = "\n".join(out)
        return first, ("…（前面省略）\n" + text[-SESSION_CAP:]) if len(text) > SESSION_CAP else text

    def memories(self, since, skip):
        out = []
        for d in sorted((HOME / "projects").glob("*/memory")):
            if skip(d.parent):
                continue
            idx = d / "MEMORY.md"
            files = [f for f in d.glob("*.md") if f.name != "MEMORY.md" and f.stat().st_mtime >= since.timestamp()]
            files.sort(key=lambda f: -f.stat().st_mtime)
            index = idx.read_text("utf-8", errors="replace") if idx.exists() else ""
            if index.strip() or files:
                out.append((d.parent.name.strip("-"), index, [(f.name, f.read_text("utf-8", errors="replace")) for f in files]))
        return out
