"""Terminal interface for persisted chats."""

import curses
import sys
from concurrent.futures import Future
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Literal
from uuid import uuid4

from ..events import AgentEvent, append_event
from ..llm.config import ChatModelChoice, DEFAULT_PROFILE, ModelOptions, list_chat_models, load_config, normalize_profile
from ..sessions.service import send_message
from ..sessions.store import SESSION_ROOT, SessionSummary, list_sessions, load_session
from .terminal import cell_width, draw_line, select_item, wrap_text


CHAT_COMMANDS = {
    "/new": "开启新对话",
    "/sessions": "选择历史会话",
    "/model": "切换模型，可直接输入 /model <模型ID>",
    "/help": "查看命令",
}
ChatAction = Literal["sessions", "model"]
ACTIVITY_LABELS = {
    "reasoning": "模型推理",
    "summary": "推理摘要",
    "plan": "Plan · 计划",
    "execute": "Execute · 执行",
    "observe": "Observe · 观察",
}


class ChatView:
    def __init__(self, options: ModelOptions, session_root: Path):
        self.session_id = uuid4().hex
        self.history_profile = options["profile"]
        self.options = options
        self.session_root = session_root
        self.messages: list[dict[str, str]] = []
        self.activity: dict[int, list[AgentEvent]] = {}
        self.active_events: list[AgentEvent] = []
        self.active_reply: list[str] = []
        self.events: SimpleQueue[AgentEvent] = SimpleQueue()
        self.draft = ""
        self.cursor = 0
        self.scroll = 0
        self.status = "就绪"
        self.help_open = False
        self.pending: Future[str] | None = None
        self.model_label = options["model"] or "配置中的默认模型"
        try:
            self.model_label = load_config(**options).model
        except (OSError, ValueError) as error:
            self.status = str(error)

    def open_session(self, session: SessionSummary) -> None:
        try:
            transcript = load_session(session.session_id, self.session_root, profile=session.profile)
        except (OSError, ValueError) as error:
            self.status = f"读取历史失败：{error}"
            return
        if not transcript.messages:
            self.status = "此会话没有已保存的消息。"
            return
        self.session_id = session.session_id
        self.history_profile = session.profile
        self.messages = transcript.messages
        self.activity = transcript.activity
        self.clear_turn_preview()
        self.scroll = 0
        self.status = "已打开会话"

    def switch_model(self, choice: ChatModelChoice) -> None:
        try:
            config = load_config(choice.profile, model=choice.model)
        except (OSError, ValueError) as error:
            self.status = f"切换模型失败：{error}"
            return
        self.model_label = config.model
        self.options = {"profile": choice.profile, "model": choice.model}
        self.status = "已切换模型"

    def clear_composer(self) -> None:
        self.draft = ""
        self.cursor = 0

    def clear_turn_preview(self) -> None:
        self.active_events = []
        self.active_reply.clear()

    def run_command(self, command: str, argument: str) -> ChatAction | None:
        self.clear_composer()
        if command == "/model" and argument:
            self.switch_model(ChatModelChoice(self.options["profile"], argument))
        elif argument:
            self.status = f"用法：{command}"
        elif command == "/help":
            self.help_open = True
        elif command == "/sessions":
            return "sessions"
        elif command == "/model":
            return "model"
        elif command == "/new":
            self.session_id = uuid4().hex
            self.messages = []
            self.activity = {}
            self.clear_turn_preview()
            self.scroll = 0
            self.status = "已开启新对话"
        return None

    def submit(self) -> ChatAction | None:
        if self.pending is not None or not self.draft.strip():
            return None
        prompt = self.draft
        command_line = prompt.strip()
        if command_line.startswith("/") and "\n" not in command_line:
            command, *arguments = command_line.split(maxsplit=1)
            if command in CHAT_COMMANDS:
                return self.run_command(command, arguments[0] if arguments else "")
        pending: Future[str] = Future()
        self.pending = pending
        self.clear_turn_preview()
        self.scroll = 0
        self.status = "等待模型回复…"

        def request_reply() -> None:
            try:
                reply = send_message(
                    self.session_id, prompt, self.session_root,
                    profile=self.history_profile, api_profile=self.options["profile"], model=self.options["model"],
                    on_event=self.events.put,
                )
            except Exception as error:
                pending.set_exception(error)
            else:
                pending.set_result(reply)

        Thread(target=request_reply, daemon=True).start()
        return None

    def receive(self) -> None:
        completed = self.pending if self.pending is not None and self.pending.done() else None
        while True:
            try:
                event = self.events.get_nowait()
            except Empty:
                break
            if event["kind"] == "status":
                self.status = event["text"]
            elif event["kind"] == "answer_delta":
                self.active_reply.append(event["text"])
                self.status = "正在生成回答…"
            else:
                if event["kind"] == "plan":
                    self.active_reply.clear()
                append_event(self.active_events, event)
        if completed is None:
            return
        self.pending = None
        try:
            reply = completed.result()
        except Exception as error:
            self.status = f"发送失败：{error}"
            return

        if self.active_events:
            self.activity[len(self.messages) + 1] = self.active_events
        self.clear_turn_preview()
        self.messages.extend(({"role": "user", "content": self.draft}, {"role": "assistant", "content": reply}))
        self.clear_composer()
        self.scroll = 0
        self.status = "已保存"
        try:
            transcript = load_session(self.session_id, self.session_root, profile=self.history_profile)
            self.messages = transcript.messages
            self.activity = transcript.activity
        except (OSError, ValueError):
            self.status = "回复已保存，历史刷新失败。"

    def handle_key(self, key: str | int, page: int) -> ChatAction | None:
        if self.help_open:
            if key in ("\x1b", "\r", curses.KEY_ENTER):
                self.help_open = False
        elif key in (curses.KEY_UP, curses.KEY_PPAGE):
            self.scroll += page if key == curses.KEY_PPAGE else 1
        elif key in (curses.KEY_DOWN, curses.KEY_NPAGE):
            self.scroll = max(0, self.scroll - (page if key == curses.KEY_NPAGE else 1))
        elif key == "\x0c":
            self.scroll = 0
        elif self.pending is not None:
            return None
        elif key in ("\r", curses.KEY_ENTER):
            return self.submit()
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
        return None

    def draw(self, screen, user_style: int, agent_style: int) -> None:
        height, width = screen.getmaxyx()
        screen.erase()
        draw_line(screen, 0, "建筑实验 Agent", curses.A_BOLD)
        draw_line(screen, 1, f"模型 {self.model_label}  ·  {self.options['profile']}  ·  会话 {self.session_id}", curses.A_DIM)
        if self.help_open:
            draw_line(screen, 3, "聊天命令", curses.A_BOLD)
            for row, (command, description) in enumerate(CHAT_COMMANDS.items(), start=5):
                draw_line(screen, row, f"{command}  {description}")
            draw_line(screen, 10, "Enter 或 Esc 返回聊天", curses.A_DIM)
            screen.refresh()
            return
        if height < 13 or width < 34:
            draw_line(screen, 3, "请拉大窗口以查看对话和输入区。")
            draw_line(screen, height - 2, "Esc 退出   Ctrl+C 中断", curses.A_REVERSE)
            screen.refresh()
            return
        if self.pending is None:
            draw_line(screen, 2, "/sessions 历史   /model 模型   /help 命令", curses.A_DIM)

        rows: list[tuple[str, int]] = []

        def add_activity(events: list[AgentEvent]) -> None:
            for event in events:
                rows.append((ACTIVITY_LABELS[event["kind"]], curses.A_DIM))
                rows.extend((line, 0) for line in wrap_text(event["text"], width - 3))
                rows.append(("", 0))

        messages = self.messages
        if self.pending is not None:
            messages = [*messages, {"role": "user", "content": self.draft}]
        for index, message in enumerate(messages):
            add_activity(self.activity.get(index, []))
            is_user = message["role"] == "user"
            label = "你" if is_user else "Agent"
            if self.pending is not None and index == len(messages) - 1:
                label = "你（发送中）"
            rows.append((label, user_style if is_user else agent_style))
            rows.extend((line, 0) for line in wrap_text(message["content"], width - 3))
            rows.append(("", 0))
        add_activity(self.active_events)
        if self.active_reply:
            label = "Agent（生成中）" if self.pending is not None else "Agent（未完成）"
            rows.append((label, agent_style))
            rows.extend((line, 0) for line in wrap_text("".join(self.active_reply), width - 3))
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
            draw_line(screen, composer, "正在处理这条消息", curses.A_DIM)
        screen.refresh()


def show_sessions(screen, view: ChatView) -> None:
    try:
        sessions = list_sessions(view.session_root)
    except (OSError, ValueError) as error:
        view.status = f"读取会话列表失败：{error}"
        return
    items = [(session.title, f"会话 {session.session_id}  ·  {session.profile}") for session in sessions]
    active = next(
        (index for index, session in enumerate(sessions)
         if (session.session_id, session.profile) == (view.session_id, view.history_profile)),
        None,
    )
    selected = select_item(screen, "历史会话", items, "发送消息并收到回复后，会话会出现在此处。", active=active)
    if selected is not None:
        view.open_session(sessions[selected])


def show_models(screen, view: ChatView) -> None:
    try:
        models = list_chat_models()
    except OSError as error:
        view.status = f"读取模型列表失败：{error}"
        return
    current = ChatModelChoice(view.options["profile"], view.model_label)
    if view.options["model"] and current not in models:
        models.insert(0, current)
    items = [(f"{choice.model}  ·  {choice.profile}", "") for choice in models]
    active = models.index(current) if current in models else None
    selected = select_item(
        screen, "切换模型", items, "没有可用的本地模型配置。", active=active, accept_label="切换",
    )
    if selected is not None:
        view.switch_model(models[selected])


def show_chat(screen, options: ModelOptions, session_root: Path) -> None:
    view = ChatView(options, session_root)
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
            if key == "\x04" or (key == "\x1b" and not view.help_open):
                return
            if key == "\x03":
                raise KeyboardInterrupt
            action = view.handle_key(key, max(1, screen.getmaxyx()[0] - 10))
            if action == "sessions":
                show_sessions(screen, view)
            elif action == "model":
                show_models(screen, view)
    finally:
        curses.nl()
        curses.noraw()


def run_tui(
    *,
    profile: str = DEFAULT_PROFILE,
    model: str | None = None,
    session_root: Path = SESSION_ROOT,
) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("请在交互终端运行聊天界面。", file=sys.stderr)
        return 2
    try:
        options: ModelOptions = {"profile": normalize_profile(profile), "model": model}
        curses.wrapper(show_chat, options, session_root)
    except KeyboardInterrupt:
        return 130
    except (ValueError, curses.error) as error:
        print(f"无法打开聊天界面：{error}", file=sys.stderr)
        return 2
    return 0
