"""foreman.cmd 的后半段：把引擎同步到 ~/.foreman，再用装好的那份执行。"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from foreman import cli, install          # noqa: E402

code = cli.main(["sync"])
sys.exit(code or subprocess.call([sys.executable, "-m", "foreman", *sys.argv[1:]], env={**os.environ, **install.env()}))
