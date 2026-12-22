import subprocess
import sys

import pytest

macos = pytest.importorskip("foreman.osal.macos") if sys.platform == "darwin" else pytest.skip("只在 macOS 上跑", allow_module_level=True)


@pytest.mark.parametrize("env,where,first", [("rex", "Rex", "run"), ("iTerm.app", "iTerm", "-e"), ("ghostty", "Ghostty", "-e"),
                                             ("Apple_Terminal", "终端", "-e"), ("vscode", "终端", "-e"), ("", "终端", "-e")])
def test_opens_in_the_terminal_we_are_in(monkeypatch, tmp_path, env, where, first):
    ran = []
    monkeypatch.setenv("TERM_PROGRAM", env)
    monkeypatch.setattr(macos, "_ok", lambda argv: ran.append(argv) or True)
    assert where in macos.MacOS().open_terminal(["claude", "--resume", "s1"], tmp_path)
    assert len(ran) == 1 and ran[0][1] == first and "s1" in " ".join(ran[0]) and str(tmp_path) in " ".join(ran[0])


def test_falls_back_to_system_terminal(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setenv("TERM_PROGRAM", "rex")
    monkeypatch.setattr(macos, "_ok", lambda argv: ran.append(argv) or "Terminal" in argv[-1])
    assert "终端" in macos.MacOS().open_terminal(["claude"], tmp_path) and len(ran) == 2
    monkeypatch.setattr(macos, "_ok", lambda argv: False)
    assert macos.MacOS().open_terminal(["claude"], tmp_path) == ""


@pytest.mark.parametrize("name", list(macos.SCRIPTS))
def test_scripts_compile(name, tmp_path):
    app = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "ghostty": "Ghostty"}[name]
    if not any((macos.Path(d) / f"{app}.app").exists() for d in ("/Applications", "/System/Applications/Utilities")):
        pytest.skip(f"没装 {app}")
    r = subprocess.run(["/usr/bin/osacompile", "-o", str(tmp_path / "x.scpt"), "-e", macos.SCRIPTS[name] % macos._escaped('cd "/a b"')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
