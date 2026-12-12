import curses
import unittest
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agent.sessions.service import send_message
from agent.sessions.store import list_sessions
from agent.ui.markdown import render_markdown
from agent.ui.terminal import cell_width
from agent.ui.tui import ChatView


TABLE = (
    "| 模型 | 修订 | 规模 | 气象文件 |\n"
    "|---|---|---|---|\n"
    "| 荔园 2 栋 | `liyuan_20261111_131704` | 3371 对象 / 103 空间 | 实测 2023-07-02 ~ 2023-08-30 |"
)
REPLY = f"**围护结构与得热**\n两个模型都有 `OS:Surface`。\n\n{TABLE}"


class TuiMarkdownTest(unittest.TestCase):
    def test_narrow_table_preserves_revision_and_dates(self):
        for width in (31, 75):
            with self.subTest(width=width):
                rows = ["".join(text for text, _ in line) for line in render_markdown(TABLE, width)]
                self.assertTrue(all(sum(map(cell_width, row)) <= width for row in rows))
                cells = [row.split("│") for row in rows if row.startswith("│")]
                revision = "".join(row[2].strip() for row in cells)
                self.assertEqual(revision, "修订liyuan_20261111_131704")
                weather = "".join(row[4].replace(" ", "") for row in cells)
                self.assertIn("实测2023-07-02~2023-08-30", weather)

    def test_stream_and_reopened_reply_draw_the_same_markdown(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        with patch("agent.sessions.service.run_agent", return_value=REPLY):
            send_message("markdown", "保留 **用户输入**", root)
        with patch("agent.ui.tui.load_config"):
            view = ChatView({"profile": "default", "model": "offline"}, root)
        view.draft = "保留 **用户输入**"
        view.pending = Future()
        for part in (REPLY[:4], REPLY[4:]):
            view.events.put({"kind": "answer_delta", "text": part})
            view.receive()

        screen = Mock()
        screen.getmaxyx.return_value = (35, 90)
        with patch("curses.ACS_HLINE", 0, create=True):
            view.draw(screen, 0, 0)
            preview = screen.addstr.call_args_list[:]
            screen.reset_mock()

            view.pending = None
            view.open_session(list_sessions(root)[0])
            view.draw(screen, 0, 0)
            reopened = screen.addstr.call_args_list

        self.assertEqual(view.messages[-1]["content"], REPLY)
        for draw_calls in (preview, reopened):
            spans = {call.args[2]: call.args[3] for call in draw_calls}
            self.assertIn("保留 **用户输入**", spans)
            self.assertTrue(spans["围护结构与得热"] & curses.A_BOLD)
            self.assertTrue(spans["OS:Surface"] & curses.A_REVERSE)
            self.assertIn("liyuan_20261111_131704", spans)
            self.assertFalse(any("|---|" in text for text in spans))
