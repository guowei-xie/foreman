"""自定义命令：运行用户登记的只读命令，把输出当材料。接自己的系统用它，具体接什么只写在本机配置里。"""
from __future__ import annotations

import subprocess
import tempfile
import time

from .. import lark, osal
from ..util import clean_env, log, redact
from .base import Ctx, Source

SECONDS, CHARS = 120, 40_000                           # 每条命令：最多跑多久、输出最多留多少字


def run(argv: list[str], timeout: float = SECONDS) -> str:
    """不经过 shell，参数原样传给程序。返回标准输出；退出码不是 0 就报错。"""
    o = osal.current()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            p = subprocess.Popen(o.argv(argv), stdin=subprocess.DEVNULL, stdout=out, stderr=err, env={**clean_env(), "PYTHONUTF8": "1"}, **o.popen_args())
        except OSError as e:
            raise RuntimeError(f"启动不了：{e}") from None
        try:
            p.wait(timeout)
        except BaseException as e:
            o.kill_tree(p.pid)
            p.wait()
            if isinstance(e, subprocess.TimeoutExpired):
                raise lark.Transient(f"跑了 {timeout:.0f} 秒还没结束，已停止") from None
            raise
        text = []
        for f in (out, err):
            f.seek(0)
            text.append(f.read().decode("utf-8", errors="replace").strip())
    if p.returncode:
        raise RuntimeError(f"退出码 {p.returncode}：{redact(text[1] or text[0])[-300:]}")
    return text[0]


class Commands(Source):
    name, title = "commands", "自定义命令"
    desc = "你登记的只读命令，每次采集时运行，用来接入自己的系统"
    default = False                                    # 要先登记
    material = "- 自定义命令/：用户登记的命令这次的输出，每条命令一份。是当前的状态，不一定是新变化；写着「没取到」的不能当成没有内容。放进 self 时「来源」填「其他」"

    def about(self, opts: dict) -> str:
        """用户写的说明放在提示词里，不放进材料：材料里的文字一律不算指令。"""
        return "\n".join([self.material, *(f"  · {i}.md「{x['name']}」" + (f"，用户的说明：{x['note']}" if x.get("note") else "")
                                           for i, x in enumerate(opts.get("items") or [], 1))])

    def collect(self, ctx: Ctx) -> str:
        items, bad = ctx.opts.get("items") or [], []
        if not items:
            raise RuntimeError("还没有登记命令")
        for i, x in enumerate(items, 1):
            try:
                left = ctx.deadline - time.monotonic()
                if left <= 0:
                    raise lark.Transient("超过这个来源的时间上限")
                body = run(x["command"], min(SECONDS, left)) or "（没有输出）"
                if len(body) > CHARS:
                    body = f"（输出太长，只留了前 {CHARS} 字，共 {len(body)} 字）\n{body[:CHARS]}"
            except Exception as e:
                log(f"自定义命令「{x['name']}」没取到：{e}")
                bad.append((x["name"], e))
                body = f"（这次没取到：{e}）"
            ctx.write(f"{self.title}/{i}.md", f"# {x['name']}\n\n{body}\n")
        if len(bad) == len(items):
            raise (lark.Transient if any(isinstance(e, lark.Transient) for _, e in bad) else RuntimeError)("；".join(f"{n}：{e}" for n, e in bad))
        return f"{len(items) - len(bad)} 条命令" + (f"（没取到：{'、'.join(n for n, _ in bad)}）" if bad else "")
