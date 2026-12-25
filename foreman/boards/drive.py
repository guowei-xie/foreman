"""把产物存进用户自己飞书云空间的固定文件夹，拿到能直接打开的链接。不改分享权限。"""
from __future__ import annotations

import re
from pathlib import Path

from .. import config, lark

FOLDER = "主动助理产物"
SCOPES = ("drive:file:upload", "space:folder:create")
GONE = 1061044                                        # 文件夹被删掉了


def _need(r: dict, what: str) -> dict:
    if not r.get("ok"):
        raise RuntimeError(f"{what}失败：{r.get('error')}")
    return r["data"]


def _folder(new: bool = False) -> str:
    f = config.home() / "state" / "drive.json"
    d = config.read_json(f, {})
    if new or not d.get("folder"):
        d["folder"] = _need(lark.call(["drive", "+create-folder", "--name", FOLDER], timeout=60), "建产物文件夹")["folder_token"]
        config.write_json(f, d)
    return d["folder"]


def put(path: Path, name: str, token: str = "") -> dict:
    """返回 {"token", "url"}。带 token 是覆盖原文件，链接不变；原文件不在了就另存一份。"""
    name = (re.sub(r'[\\/:*?"<>|\s]+', " ", name).strip() or "产物") + path.suffix

    def up(folder: str, old: str = "") -> dict:       # lark-cli 只接受当前目录下的相对路径
        return lark.call(["drive", "+upload", "--file", f"./{path.name}", "--name", name, "--folder-token", folder,
                          *(["--file-token", old] if old else [])], cwd=path.parent, retries=2, timeout=120)
    folder = _folder()
    r = up(folder, token) if token else {}
    if not r.get("ok"):
        r = up(folder)
    if (r.get("error") or {}).get("code") == GONE:
        r = up(_folder(new=True))
    d = _need(r, "存产物到云空间")
    return {"token": d["file_token"], "url": d["url"]}
