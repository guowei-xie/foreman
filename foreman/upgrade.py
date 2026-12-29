"""查新版和升级：更新插件，再把后台换成新版。两步都做完才算升级——后台跑的是 ~/.foreman 里的一份拷贝。"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, agents, config, install
from .util import log

BUSY_WAIT = 60            # 后台正忙时最多等多久（秒）
STOP, TODO = "不能退回：", "要你做："


def num(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v.split("-")[0])[:3])


def engine() -> str:
    """后台现在跑的版本；还没装过后台就是当前这份。"""
    return install.current().split("-")[0] or __version__


def changes(text: str, old: str, new: str) -> list[tuple[str, list[str]]]:
    """更新记录里 old 之后、到 new 为止的各版本，从旧到新。"""
    got = []
    for part in re.split(r"(?m)^## +", text)[1:]:
        ver, _, body = part.partition("\n")
        if re.match(r"\d+\.\d+", ver) and num(old) < num(ver) <= num(new):
            got.append((ver.strip(), [x[2:].strip() for x in body.splitlines() if x.startswith("- ")]))
    return sorted(got, key=lambda x: num(x[0]))


def look(agent) -> dict:
    """联网查一次。{现在, 最新, 变化}；查不到就抛错。"""
    root = agent.refresh_plugin()
    new, old = config.read_json(root / ".claude-plugin" / "plugin.json", {})["version"], engine()
    f = root / "CHANGELOG.md"
    return {"现在": old, "最新": new, "变化": changes(f.read_text("utf-8"), old, new) if f.exists() else []}


def describe(rows: list[tuple[str, list[str]]]) -> str:
    out = [f"{v}\n" + "\n".join(f"- {x}" for x in xs if not x.startswith((STOP, TODO))) for v, xs in rows]
    for head, mark in (("⚠️ 升级后不能退回", STOP), ("👉 要你做", TODO)):
        hit = [f"- {x[len(mark):]}" for _, xs in rows for x in xs if x.startswith(mark)]
        if hit:
            out.append(head + "\n" + "\n".join(hit))
    return "\n\n".join(out)


def notice(agent, now: datetime) -> str:
    """每天查一次，返回比后台新的版本号，没有就返回空串。查不到不影响简报。"""
    f = config.home() / "state" / "release.json"
    st = config.read_json(f, {})
    if st.get("date") != f"{now:%Y-%m-%d}":
        try:
            st = {"date": f"{now:%Y-%m-%d}", "latest": look(agent)["最新"]}
            config.write_json(f, st)
        except Exception as e:
            log(f"查新版没成功，下次再查：{type(e).__name__} {str(e)[:150]}")
    new = st.get("latest") or ""
    return new if new and num(new) > num(engine()) else ""


def _new(root_env: dict, *args: str) -> subprocess.CompletedProcess:
    """另起进程跑新版的代码，当前进程里还是旧的。"""
    return subprocess.run([sys.executable, "-m", "foreman", *args], env={**os.environ, **root_env}, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, cwd=config.home())      # 当前目录里有 foreman 文件夹时会抢先被加载


def checkup() -> str:
    p = _new(install.env(), "doctor")
    return (p.stdout or p.stderr).strip()


def run(cfg: dict, *, check: bool = False, yes: bool = False, sleep=time.sleep) -> tuple[int, str]:
    """返回 (退出码, 给用户看的话)。退出码 3 = 要用户先同意，4 = 只差后台没换。"""
    agent = agents.get(cfg)
    try:
        r = look(agent)
    except Exception as e:
        raise RuntimeError(f"没查到新版（现在是 {engine()}）：{str(e)[:300]}") from e
    old, new, rows = r["现在"], r["最新"], r["变化"]
    if num(new) <= num(old):
        from .setup import offers                     # 插件自动更新的不经过下面的体检，在这里补问
        return 0, f"已经是最新版 {old}，不用升级。\n\n{offers()}".strip()
    news = f"{old} → {new}\n\n{describe(rows)}".strip()
    if check:
        return 0, f"有新版：{news}\n\n（只是查看，还没有升级）"
    if not yes and any(x.startswith(STOP) for _, xs in rows for x in xs):
        return 3, f"还没有升级，要先问用户同不同意：{news}\n\n用户同意后运行 foreman upgrade --yes"
    root = agent.update_plugin()
    got = config.read_json(root / ".claude-plugin" / "plugin.json", {})["version"]
    if num(got) < num(new):
        raise RuntimeError(f"插件没有更新成功，还是 {got}，后台也没有动")
    # 用新版自己的代码换后台；它以后怎么换由它自己决定
    for left in range(BUSY_WAIT // 10, -1, -1):
        p = _new({**install.env(), "PYTHONPATH": str(root)}, "sync")
        if p.returncode:
            raise RuntimeError(f"插件已更新到 {got}，但后台没换成功：{(p.stderr or p.stdout)[-300:]}")
        if num(engine()) >= num(got):
            break
        if left:
            sleep(10)
    else:
        return 4, f"插件已更新到 {got}，但后台正在处理卡片或出简报，这次没换，仍是 {engine()}。等它忙完，再说一次「升级主动助理」就能接着完成。"
    log(f"已升级：{old} → {got}")
    return 0, f"已升级，插件和后台都换好了：{news}\n\n体检：\n{checkup()}\n\n已经打开的 Claude Code 窗口要输入 /reload-plugins 或重开，斜杠命令才会用上新版。"
