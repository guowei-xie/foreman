"""Windows 适配。解析和登记内容在哪个系统上都测；锁、进程、计划任务只在 Windows 上真跑。"""
import json
import subprocess
import sys
import time
import xml.dom.minidom
from pathlib import Path

import pytest

from foreman import config, install, osal
from foreman.agents.claude import Claude
from foreman.agents.base import Caps
from foreman.core import perms
from foreman.osal.windows import Windows, unshim
from foreman.util import tidy

ROOT = Path(__file__).resolve().parent.parent
on_windows = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上跑")
SHIM = '@ECHO off\r\nSET dp0=%~dp0\r\nIF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n)\r\n"%_prog%"  "%dp0%\\{}" %*\r\n'


def put(p: Path, text: str = "") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, "utf-8")
    return p


def test_npm_shim_resolves_to_real_program(tmp_path):
    js = put(tmp_path / "node_modules/@x/cli/scripts/run.js")
    shim = put(tmp_path / "lark-cli.cmd", SHIM.format("node_modules\\@x\\cli\\scripts\\run.js"))
    node = put(tmp_path / "node.exe")
    assert unshim(str(shim)) == [str(node), str(js)]
    native = put(tmp_path / "node_modules/@x/cli/bin/lark-cli.exe")
    assert unshim(str(shim)) == [str(native)]                                 # 同一个包里有原生程序就直接用
    exe = put(tmp_path / "node_modules/y/bin/claude.exe")
    assert unshim(str(put(tmp_path / "claude.cmd", '"%dp0%\\node_modules\\y\\bin\\claude.exe"   %*'))) == [str(exe)]
    other = put(tmp_path / "tool.cmd", "echo hi")
    assert unshim(str(other)) == [str(other)] and unshim("C:/a/b.exe") == ["C:/a/b.exe"]


def test_task_xml_every_minute_and_escaped():
    x = Windows.xml("poll", ["C:/Py & co/pythonw.exe", "C:/a b/foreman-task.pyw", "poll", "--due"], "S-1-5-21-1")
    d = xml.dom.minidom.parseString(x.encode("utf-16"))
    text = lambda t: d.getElementsByTagName(t)[0].firstChild.data
    assert text("Interval") == "PT1M" and text("MultipleInstancesPolicy") == "IgnoreNew" and text("ExecutionTimeLimit") == "PT0S"
    assert text("Command") == "C:/Py & co/pythonw.exe" and text("Arguments") == '"C:/a b/foreman-task.pyw" poll --due'
    assert text("RunLevel") == "LeastPrivilege" and text("DisallowStartIfOnBatteries") == "false"


def test_write_rule_uses_drive_form():
    t = Claude.tools(Caps(write_dirs=["C:/Users/me/.foreman/cards/r1"], commands=[]))
    assert "Write(//c/Users/me/.foreman/cards/r1/**)" in t


def test_paths_with_spaces_are_quoted_and_allowed_both_ways():
    assert perms.sh("/a/b") == "/a/b" and perms.spellings("/a/b") == ["/a/b"]
    assert perms.sh("/a b/c") == '"/a b/c"' and perms.spellings("/a b/c") == ['"/a b/c"', "'/a b/c'"]


def test_notice_hides_windows_paths_but_keeps_links():
    assert tidy(r"见 C:\Users\me\a.md，完") == "见 本地文件，完" and tidy("见 d:/x/y.md，完") == "见 本地文件，完"
    assert tidy("https://example.com/a") == "[链接](https://example.com/a)"


def test_session_registered_without_process_start():
    same = Claude._same
    assert same({"startedAt": 1_000_000}, 995.0) and not same({"startedAt": 1_000_000}, 1200.0)      # 后启动的是复用了 pid 的别的进程
    assert not same({"startedAt": 1_000_000, "procStart": "Thu Jan 15 08:00:00 2026"}, 995.0)


def test_shell_scripts_keep_lf():
    assert "* text=auto eol=lf" in (ROOT / ".gitattributes").read_text("utf-8")
    assert b"\r" not in (ROOT / "plugins/claude/bin/foreman").read_bytes()


# ---------------------------------------------------------------- 以下在 Windows 上真跑
@pytest.fixture
def spaced(tmp_path, monkeypatch):
    """数据目录带空格和中文：用户名就是这样的人不少。"""
    h = tmp_path / "张 三" / ".foreman"
    monkeypatch.setenv("FOREMAN_HOME", str(h))
    monkeypatch.setenv("FOREMAN_PYTHON", sys.executable)
    return h


@on_windows
def test_lock_excludes_other_process_and_frees_on_exit(tmp_path):
    f, o = tmp_path / "x.lock", osal.current()
    code = f"import sys,time\nsys.path.insert(0,{str(ROOT)!r})\nfrom pathlib import Path\nfrom foreman import osal\nh=osal.current().try_lock(Path({str(f)!r}))\nprint(bool(h),flush=True)\ntime.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "True" and o.try_lock(f) is None
    p.kill(), p.wait()
    h = o.lock(f, 5)
    assert o.try_lock(f) is None
    h.close()
    o.try_lock(f).close()


@on_windows
def test_kill_tree_and_start_time():
    o = osal.current()
    child = "import subprocess,sys,time;c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);print(c.pid,flush=True);time.sleep(60)"
    t = time.time()
    p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, text=True, **o.popen_args())
    sub = int(p.stdout.readline())
    assert abs(o.started_at(p.pid) - t) < 5 and o.started_at(sub)
    o.kill_tree(p.pid)
    p.wait(10)
    for _ in range(50):
        if o.started_at(sub) is None:
            break
        time.sleep(0.1)
    assert o.started_at(sub) is None and o.started_at(p.pid) is None


@on_windows
def test_both_entries_start_engine(spaced):
    bash = Windows.bash()
    assert bash, "找不到 Git Bash"
    b = ROOT / "plugins" / "claude" / "bin"
    r = subprocess.run([bash, "-c", f'"{b / "foreman"}" config'], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0 and "主动助理" not in r.stderr, r.stderr
    assert json.loads(r.stdout)["agent"] == "claude"
    c = subprocess.run(["cmd.exe", "/d", "/c", str(b / "foreman.cmd"), "config"], capture_output=True, text=True, encoding="utf-8")
    assert c.returncode == 0 and c.stdout == r.stdout, c.stderr
    # 后台会话里用的固定入口，写法和权限清单里的一致
    f = subprocess.run([bash, "-c", f"{perms.launcher()} config"], capture_output=True, text=True, encoding="utf-8")
    assert f.returncode == 0 and f.stdout == r.stdout, f.stderr
    bad = subprocess.run(["cmd.exe", "/d", "/c", str(b / "foreman.cmd"), "take", "没有这张卡"], capture_output=True)
    assert bad.returncode != 0


@on_windows
def test_scheduled_task_really_runs(spaced):
    o = osal.current()
    assert install.sync() == "updated"
    config.update({"profile": {"role": "测试"}})
    jobs = {"poll": [*install.launcher(), "config"], "collect": [*install.launcher(), "config", "--help"]}
    out = spaced / "state" / "task-config.log"
    try:
        o.schedule(jobs)
        assert o.schedule_status() == {"poll": True, "collect": True} and o.schedule_current(jobs)
        assert not o.schedule_current({**jobs, "poll": [*install.launcher(), "poll"]})
        for _ in range(150):                       # 不手动触发，等它自己按分钟跑
            if out.exists() and "测试" in out.read_text("utf-8", errors="replace"):
                break
            time.sleep(1)
        info = subprocess.run(["schtasks", "/Query", "/TN", o.label("poll"), "/V", "/FO", "LIST"], capture_output=True, text=True, errors="replace").stdout
        assert out.exists() and "测试" in out.read_text("utf-8", errors="replace"), info
    finally:
        o.unschedule()
    assert o.schedule_status() == {"poll": False, "collect": False}


@on_windows
def test_agent_run_passes_prompt_through_npm_shim(spaced, tmp_path):
    """用假的 claude 走完整条启动路径：长提示词、中文、引号换行都要原样到达。"""
    js = put(tmp_path / "node_modules/x/cli.js", """
let s='';process.stdin.setEncoding('utf8');process.stdin.on('data',d=>s+=d).on('end',()=>{
console.log(JSON.stringify({type:'assistant',message:{id:'1',content:[{type:'text',text:s+'|'+process.argv.includes('Bash(a "b c" %PATH%:*)')}]}}));
console.log(JSON.stringify({type:'result',session_id:'s'}))})""")
    shim = put(tmp_path / "claude.cmd", SHIM.format("node_modules\\x\\cli.js"))
    assert js.exists()
    a = Claude({"claude_bin": str(shim)})
    prompt = '第一行 "引号" %PATH% & | ^\n第二行' + "长" * 40_000
    pids = []
    r = a.run(prompt, Caps(commands=['a "b c" %PATH%']), tmp_path, session="s", on_start=pids.append)
    assert r.texts == [prompt + "|true"] and pids


@on_windows
def test_open_terminal_starts_in_card_dir(tmp_path, monkeypatch):
    d = tmp_path / "卡 片"
    d.mkdir()
    monkeypatch.setattr("foreman.osal.windows.shutil.which", lambda n, *a, **k: None if n == "wt" else n)
    code = "import os;open('here.txt','w',encoding='utf-8').write(os.getcwd()+str('CLAUDE_CODE_X' in os.environ))"
    monkeypatch.setenv("CLAUDE_CODE_X", "1")
    assert osal.current().open_terminal([sys.executable, "-c", code], d) == "新的控制台窗口"
    for _ in range(50):
        if (d / "here.txt").exists() and (d / "here.txt").read_text("utf-8"):
            break
        time.sleep(0.2)
    t = (d / "here.txt").read_text("utf-8")
    assert t.endswith("卡 片False")


@on_windows
def test_config_survives_concurrent_readers(spaced):
    f = config.home() / "c.json"
    config.write_json(f, {"n": 0})
    code = f"import sys,time\nsys.path.insert(0,{str(ROOT)!r})\nfrom pathlib import Path\nfrom foreman import config\nfor _ in range(1500): config.read_json(Path({str(f)!r}),None);time.sleep(0.001)"
    ps = [subprocess.Popen([sys.executable, "-c", code]) for _ in range(3)]
    for i in range(300):
        config.write_json(f, {"n": i})
    assert [p.wait() for p in ps] == [0, 0, 0]
