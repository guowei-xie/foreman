import subprocess

import pytest

from foreman import lark

REAL = lark.call                       # conftest 会换掉它，这里要测真的


@pytest.mark.parametrize("out,err,code,transient", [('{"ok": true}', "tip: x", None, False), ("", 'tip: run --params \'{"id":"me"}\'\n{"ok": false, "error": {"code": 1230006}}', 1230006, False),
                                                    ("", 'tip: run it\n{"ok": false, "error": {"code": 1230006}}', 1230006, False),
                                                    ("", 'tip: run it\n{"ok": false, "error": {"code": 99991400}}', 99991400, True), ("", "崩了", None, False)])
def test_reads_error_after_a_tip(monkeypatch, out, err, code, transient):
    monkeypatch.setattr(lark, "binary", lambda: ["x"])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, err))
    r = REAL(["mail"], retries=1)
    assert (r.get("error") or {}).get("code") == code and r["transient"] is transient
