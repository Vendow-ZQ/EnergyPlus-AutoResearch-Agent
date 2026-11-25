"""Terminal chat interface backed by the existing persisted model sessions."""

import curses
import sqlite3
import sys
import unicodedata
from concurrent.futures import Future
from pathlib import Path
from threading import Thread

from ..research.model_client import DEFAULT_PROFILE, load_config, normalize_profile
from .chat_session import DATABASE, ModelOptions, load_history, send_message


def cell_width(character: str) -> int:
    if unicodedata.combining(character):
        return 0
    return 2 if unicodedata.east_asian_width(character) in ("W", "F") else 1


def wrap_text(text: str, width: int) -> list[str]:
    rows = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n"):
        row = []
        used = 0
        for character in line:
            if not character.isprintable():
                continue
            cells = cell_width(character)
            if used + cells > width:
                rows.append("".join(row))
                row = []
                used = 0
            row.append(character)
            used += cells
        rows.append("".join(row))
    return rows


def draw_line(screen, row: int, text: str, style: int = 0, column: int = 2) -> None:
    height, width = screen.getmaxyx()
    if 0 <= row < height and column < width - 1:
        clipped = wrap_text(text, width - column - 1)[0]
        if clipped:
            screen.addstr(row, column, clipped, style)


class ChatView:
    def __init__(self, session_id: str, options: ModelOptions, database: Path):
        self.session_id = session_id
        self.options = options
        self.database = database
        self.messages: list[dict[str, str]] = []
        self.draft = ""
        self.cursor = 0
        self.scroll = 0
        self.status = "就绪"
        self.pending: Future[str] | None = None
        self.model_label = options["model"] or "配置中的默认模型"
        try:
            self.model_label = load_config(**options)["LLM_MODEL"]
        except (OSError, ValueError) as error:
            self.status = str(error)
        try:
            self.messages = self.read_history()
        except (OSError, ValueError, sqlite3.Error) as error:
            self.status = f"读取历史失败：{error}"

    def read_history(self) -> list[dict[str, str]]:
        return load_history(self.session_id, self.database, profile=self.options["profile"])

    def submit(self) -> None:
        if self.pending is not None or not self.draft.strip():
            return
        prompt = self.draft
        pending: Future[str] = Future()
        self.pending = pending
        self.scroll = 0
        self.status = "等待模型回复…"

        def request_reply() -> None:
            try:
                reply = send_message(self.session_id, prompt, self.database, **self.options)
            except Exception as error:
                pending.set_exception(error)
            else:
                pending.set_result(reply)

        Thread(target=request_reply, daemon=True).start()

    def receive(self) -> None:
        if self.pending is None or not self.pending.done():
            return
        completed = self.pending
        self.pending = None
        try:
            reply = completed.result()
        except Exception as error:
            self.status = f"发送失败：{error}"
            return

        self.messages.extend(({"role": "user", "content": self.draft}, {"role": "assistant", "content": reply}))
        self.draft = ""
        self.cursor = 0
        self.scroll = 0
        self.status = "已保存"
        try:
            self.messages = self.read_history()
        except (OSError, ValueError, sqlite3.Error):
            self.status = "回复已保存，历史刷新失败。"

    def handle_key(self, key: str | int, page: int) -> None:
        if key in (curses.KEY_UP, curses.KEY_PPAGE):
            self.scroll += page if key == curses.KEY_PPAGE else 1
        elif key in (curses.KEY_DOWN, curses.KEY_NPAGE):
            self.scroll = max(0, self.scroll - (page if key == curses.KEY_NPAGE else 1))
        elif key == "\x0c":
            self.scroll = 0
        elif self.pending is not None:
            return
        elif key in ("\r", curses.KEY_ENTER):
            self.submit()
        elif key == curses.KEY_LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key == curses.KEY_RIGHT:
            self.cursor = min(len(self.draft), self.cursor + 1)
        elif key == curses.KEY_HOME:
            self.cursor = self.draft.rfind("\n", 0, self.cursor) + 1
        elif key == curses.KEY_END:
            ending = self.draft.find("\n", self.cursor)
            self.cursor = len(self.draft) if ending == -1 else ending
        elif key in ("\x7f", "\b", curses.KEY_BACKSPACE) and self.cursor:
            self.draft = self.draft[: self.cursor - 1] + self.draft[self.cursor :]
            self.cursor -= 1
        elif key == curses.KEY_DC:
            self.draft = self.draft[: self.cursor] + self.draft[self.cursor + 1 :]
        elif isinstance(key, str) and (key.isprintable() or key == "\n"):
            self.draft = self.draft[: self.cursor] + key + self.draft[self.cursor :]
            self.cursor += 1

    def draw(self, screen, user_style: int, agent_style: int) -> None:
        height, width = screen.getmaxyx()
        screen.erase()
        draw_line(screen, 0, "建筑实验 Agent", curses.A_BOLD)
        draw_line(screen, 1, f"会话 {self.session_id}  ·  {self.options['profile']}  ·  {self.model_label}", curses.A_DIM)
        if height < 13 or width < 34:
            draw_line(screen, 3, "请拉大窗口以查看对话和输入区。")
            draw_line(screen, height - 2, "Esc 退出   Ctrl+C 中断", curses.A_REVERSE)
            screen.refresh()
            return

        rows: list[tuple[str, int]] = []
        messages = self.messages
        if self.pending is not None:
            messages = [*messages, {"role": "user", "content": self.draft}]
        for index, message in enumerate(messages):
            is_user = message["role"] == "user"
            label = "你" if is_user else "Agent"
            if self.pending is not None and index == len(messages) - 1:
                label = "你（发送中）"
            rows.append((label, user_style if is_user else agent_style))
            rows.extend((line, 0) for line in wrap_text(message["content"], width - 3))
            rows.append(("", 0))

        page = height - 10
        self.scroll = min(self.scroll, max(0, len(rows) - page))
        end = len(rows) - self.scroll
        for row, (text, style) in enumerate(rows[max(0, end - page) : end], start=3):
            draw_line(screen, row, text, style)
        if not rows:
            draw_line(screen, 3, "输入一条消息开始对话。", curses.A_DIM)

        composer = height - 6
        screen.hline(composer - 1, 2, curses.ACS_HLINE, width - 4)
        draw_line(screen, height - 3, self.status, curses.A_BOLD)
        draw_line(screen, height - 2, "Enter 发送   Ctrl+J 换行   PgUp/PgDn 翻页   Esc 退出", curses.A_DIM)
        if self.pending is None:
            text_width = width - 5
            draft = wrap_text(self.draft, text_width)
            before_cursor = wrap_text(self.draft[: self.cursor], text_width)
            row = len(before_cursor) - 1
            column = sum(map(cell_width, before_cursor[-1]))
            if column == text_width:
                row += 1
                column = 0
                if row == len(draft):
                    draft.append("")
            offset = max(0, row - 1)
            draw_line(screen, composer, "› ", user_style)
            for line, content in enumerate(draft[offset : offset + 2], start=composer):
                draw_line(screen, line, content, column=4)
            screen.move(composer + row - offset, 4 + column)
        else:
            draw_line(screen, composer, "模型正在处理这条消息", curses.A_DIM)
        screen.refresh()


def show_chat(screen, session_id: str, options: ModelOptions, database: Path) -> None:
    view = ChatView(session_id, options, database)
    user_style = agent_style = curses.A_BOLD
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            user_style |= curses.color_pair(1)
            agent_style |= curses.color_pair(2)
        except curses.error:
            pass
    curses.raw()
    curses.nonl()
    try:
        while True:
            view.receive()
            view.draw(screen, user_style, agent_style)
            screen.timeout(100 if view.pending is not None else -1)
            try:
                key = screen.get_wch()
            except curses.error:
                continue
            if key in ("\x1b", "\x04"):
                return
            if key == "\x03":
                raise KeyboardInterrupt
            view.handle_key(key, max(1, screen.getmaxyx()[0] - 10))
    finally:
        curses.nl()
        curses.noraw()


def run_tui(
    session_id: str,
    *,
    profile: str = DEFAULT_PROFILE,
    model: str | None = None,
    database: Path = DATABASE,
) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("请在交互终端运行聊天界面。", file=sys.stderr)
        return 2
    try:
        if not session_id.strip():
            raise ValueError("会话 ID 不能为空。")
        options: ModelOptions = {"profile": normalize_profile(profile), "model": model}
        curses.wrapper(show_chat, session_id, options, database)
    except KeyboardInterrupt:
        return 130
    except (ValueError, curses.error) as error:
        print(f"无法打开聊天界面：{error}", file=sys.stderr)
        return 2
    return 0
