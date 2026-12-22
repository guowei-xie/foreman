#!/usr/bin/env python3
"""隐私检查：仓库里不得出现任何公司、个人信息或密钥。

  check_private.py            检查所有已跟踪和待提交的文件
  check_private.py --staged   只检查暂存区（pre-commit 用）
  check_private.py --history  另外检查全部提交历史，含作者、邮箱和提交说明（推送前用）

通用规则写在这里；公司名、人名、项目名这类词放在本机的 .private-words（每行一个，不入库），
否则词表本身就泄露了。CI 上没有这份词表，只跑通用规则。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = {
    "用户目录路径": r"(?:/Users/|/home/|C:\\+Users\\+)(?!(?:me|you|example|runner)\b)[A-Za-z0-9._-]+",
    "飞书 ID": r"\b(?:ou|oc|om|on|cli|omt)_[0-9a-z]{16,}\b",
    "飞书表格 ID": r"\b(?:tbl|vew|fld|rec)(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Z])[A-Za-z0-9]{10,}\b",
    "飞书租户域名": r"\b(?!open\.|www\.|example\.|your-)[a-z0-9-]+\.(?:feishu\.cn|larksuite\.com)",
    "webhook 地址": r"open-apis/bot/v2/hook/[0-9a-f-]{8,}",
    "内网域名": r"\b[a-z0-9-]+\.(?:corp|internal|intra)\.[a-z0-9.-]+",
    "密钥": r"(?:\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[A-Z0-9]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY)",
    "邮箱": r"\b[\w.+-]+@(?!example\.|localhost|users\.noreply\.github\.com|anthropic\.com)[\w-]+(?:\.[\w-]+)*\.(?:com|cn|net|org|io)\b",
    "手机号": r"(?<!\d)1[3-9]\d{9}(?!\d)",
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, errors="replace", check=True).stdout


def rules() -> dict[str, re.Pattern]:
    out = {k: re.compile(v) for k, v in RULES.items()}
    f = ROOT / ".private-words"
    words = [w.strip() for w in f.read_text("utf-8").splitlines() if w.strip() and not w.startswith("#")] if f.exists() else []
    if words:
        out["本机词表"] = re.compile("|".join(re.escape(w) for w in words), re.I)
    return out


# 项目自己的公开地址（plugin.json 的 repository）允许出现，里面的账号名在别处仍然会被拦
OWN = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text("utf-8")).get("repository") or "\0"


def scan(text: str, where: str, rs: dict[str, re.Pattern]) -> list[str]:
    """命中只报位置和类型，不回显原文。"""
    return [f"{where}:{i}  {name}" for i, line in enumerate(text.splitlines(), 1) for name, r in rs.items() if r.search(line.replace(OWN, ""))]


def main() -> int:
    rs, hits = rules(), []
    if "--staged" in sys.argv:
        files = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0")
        read = lambda f: git("show", f":{f}")
    else:
        files = git("ls-files", "-co", "--exclude-standard", "-z").split("\0")
        read = lambda f: (ROOT / f).read_text("utf-8", errors="replace") if (ROOT / f).is_file() else ""
    for f in filter(None, files):
        hits += scan(f, "文件名 " + f, rs) + scan(read(f), f, rs)
    if "--history" in sys.argv:
        hits += scan(git("log", "--all", "--format=%an %ae %cn %ce%n%B"), "提交信息", rs)
        hits += scan(git("log", "--all", "-p", "--format="), "历史改动", rs)
    if hits:
        print("发现疑似公司或个人信息，已拦下：", *hits, sep="\n  ")
        return 1
    print(f"隐私检查通过（{len([f for f in files if f])} 个文件，{len(rs)} 条规则）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
