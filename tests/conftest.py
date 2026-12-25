import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from foreman import config, lark, osal                    # noqa: E402
from foreman.agents.base import Agent, Reply              # noqa: E402
from foreman.boards.base import FIELDS, Board             # noqa: E402
from foreman.core.app import App                          # noqa: E402
from foreman.notify.base import Notifier                  # noqa: E402

if sys.platform == "linux":            # 引擎还不支持 Linux；CI 在 Linux 上测与系统无关的逻辑，文件锁等 POSIX 部分借用 macOS 的实现
    from foreman.osal.macos import MacOS

    class Posix(MacOS):
        def schedule_status(self):     # 没有 launchctl：当作定时任务都没登记
            return dict.fromkeys(("poll", "collect"), False)

    osal.current = Posix

PLAN = "===PLAN===\n# 计划\n步骤\n===SUMMARY===\n一句话结论\n待你定：要不要去重"
DONE = "===DELIVERY===\n做完了\n- 要点\n===FACTS===\n- 口径是父订单号（出处：文档）"


class FakeBoard(Board):
    def __init__(self):
        self.cards, self.uploads, self.fail_upload, self.fail_when = {}, [], False, None

    def read(self):
        return [{**dict.fromkeys(FIELDS), "标题": "", "搁置/归档": False, **c, "id": k} for k, c in self.cards.items()]

    def create(self, rows):
        ids = [f"n{len(self.cards) + i}" for i in range(len(rows))]
        self.cards.update(zip(ids, map(dict, rows)))
        return ids

    def update(self, cid, fields):
        if self.fail_when and self.fail_when(fields):
            raise RuntimeError("写看板失败")
        self.cards[cid].update(fields)

    def upload(self, cid, path):
        if self.fail_upload:
            raise RuntimeError("上传附件失败")
        self.uploads.append(Path(path).name)

    def url(self, cid=None):
        return "https://example.com/board" + (f"?record={cid}" if cid else "")


class FakeAgent(Agent):
    """另一个「Agent」：核心流程全部靠它跑通，说明核心不依赖 Claude。"""
    name, enforces_caps = "fake", True

    def __init__(self):
        self.replies, self.runs, self.opened, self.launched, self.during = [], [], {}, [], None

    def run(self, prompt, caps, cwd, *, session, resume=None, name=None, system="", timeout=0, on_start=None):
        self.runs.append({"prompt": prompt, "caps": caps, "session": session, "resume": resume, "cwd": cwd, "system": system})
        if on_start:
            on_start(999999)
        if self.during:
            self.during()
        return Reply(self.replies.pop(0), session)

    def occupied(self):
        return self.opened

    def open_session(self, session, cwd, where):
        self.launched.append((session, where))
        return "新窗口"

    def manual_open(self, session, cwd):
        return f"打开 {session}"

    def check(self):
        return "fake 1.0"


class FakeNotifier(Notifier):
    def __init__(self):
        self.sent, self.ok = [], True

    def send(self, note):
        self.sent.append(note)
        return self.ok


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """任何测试都不碰真实数据目录、飞书和定时任务。"""
    monkeypatch.setenv("FOREMAN_HOME", str(tmp_path / "home"))

    def no_lark(*a, **k):
        raise AssertionError("测试里不该真的调飞书")
    monkeypatch.setattr(lark, "call", no_lark)


@pytest.fixture
def app():
    return App(config.load(), board=FakeBoard(), notifier=FakeNotifier(), agent=FakeAgent(), os_=osal.current())


@pytest.fixture
def card(app):
    app.board.cards["r1"] = {"标题": "测试卡", "状态": "交给 agent", "类型": "文档分析"}
    return app.board.cards["r1"]
