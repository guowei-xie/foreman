"""在装了真实 Claude Code 和 lark-cli 的 Windows 上检查：找得到程序、插件装得上、装好的入口能跑。不需要登录。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from foreman import config, lark, setup                  # noqa: E402
from foreman.agents.claude import Claude                 # noqa: E402
from foreman.osal.windows import Windows                 # noqa: E402

print("lark-cli:", lark.binary())
assert lark.binary()[-1].endswith((".exe", ".js"))
assert "version" in subprocess.run([*lark.binary(), "--version"], capture_output=True, text=True, check=True).stdout
r = lark.call(["auth", "status", "--json"], retries=1, as_user=False)
print("lark auth:", str(r)[:200])
a = Claude({})
print("claude:", a.os.argv([a.binary()]), a.check())
assert a.os.argv([a.binary()])[-1].endswith((".exe", ".js"))
env = setup.check_env(config.load())
print(env)
assert all(v["ok"] for v in env.values()) and "Git Bash" in env

claude = a.os.argv([a.binary()])
for args in (["marketplace", "add", str(ROOT)], ["install", "foreman@foreman"], ["list"]):
    p = subprocess.run([*claude, "plugin", *args], capture_output=True, text=True, encoding="utf-8")
    print(args, p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert p.returncode == 0
hits = list((Path.home() / ".claude" / "plugins").rglob("bin/foreman")) or [ROOT / "plugins/claude/bin/foreman"]
print("插件入口:", hits)
for entry in ([Windows.bash(), "-c", f'"{hits[0]}" setup status'], ["cmd.exe", "/d", "/c", f"{hits[0]}.cmd", "setup", "status"]):
    p = subprocess.run(entry, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(p.returncode, p.stdout[:300], p.stderr[-300:])
    assert p.returncode == 0 and '"steps"' in p.stdout
