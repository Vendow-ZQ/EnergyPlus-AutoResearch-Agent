import curses
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, Mock, patch

from agent.llm.config import ChatModelChoice, ModelConfig, list_chat_models
from agent.sessions.service import send_message
from agent.sessions.store import list_sessions, load_history
from agent.ui.tui import CHAT_COMMANDS, ChatView, show_models, show_sessions


class ChatCommandsTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.model = self.enterContext(patch("agent.sessions.service.run_agent", return_value="模型回复"))
        self.enterContext(patch(
            "agent.ui.tui.load_config",
            side_effect=lambda profile, model=None: ModelConfig(
                "https://test.invalid/v1", "test", model or "offline", "chat_completions",
            ),
        ))

    def enter(self, view, text):
        for character in text:
            view.handle_key(character, page=5)
        return view.handle_key("\r", page=5)

    def test_each_tui_view_starts_with_an_empty_session(self):
        send_message("default", "已保存的消息", self.root)
        options = {"profile": "default", "model": None}

        first = ChatView(options, self.root)
        second = ChatView(options, self.root)

        self.assertNotEqual(first.session_id, second.session_id)
        self.assertEqual(first.messages, [])
        self.assertEqual(second.messages, [])
        self.assertEqual([session.session_id for session in list_sessions(self.root)], ["default"])

    def test_new_session_isolates_history_and_session_picker_restores_it(self):
        send_message("existing session", "旧消息\n第二行", self.root, profile="secondary")
        options = {"profile": "default", "model": None}
        view = ChatView(options, self.root)
        old_history = load_history("existing session", self.root, profile="secondary")
        self.model.reset_mock()

        self.enter(view, "/new")
        new_session = view.session_id
        self.assertNotEqual(new_session, "existing session")
        self.assertEqual(view.messages, [])
        self.assertEqual(view.draft, "")
        self.model.assert_not_called()

        self.enter(view, "新消息")
        view.pending.result(timeout=3)
        view.receive()
        self.model.assert_called_once_with([{"role": "user", "content": "新消息"}], **options, emit=ANY)

        self.assertEqual(self.enter(view, "/sessions"), "sessions")
        with patch("agent.ui.tui.select_item", return_value=1) as picker:
            show_sessions(None, view)
        entries = picker.call_args.args[2]
        self.assertEqual(entries[0][0], "新消息")
        self.assertEqual(entries[1], ("旧消息 第二行", "会话 existing session  ·  secondary"))
        self.assertEqual(view.session_id, "existing session")
        self.assertEqual(view.messages, old_history)
        self.assertEqual(load_history(new_session, self.root)[0]["content"], "新消息")
        self.assertEqual(self.model.call_count, 1)

    def test_chat_help_and_session_picker_run_locally(self):
        view = ChatView({"profile": "default", "model": None}, self.root)
        self.enter(view, "/help")
        self.assertTrue(view.help_open)
        view.handle_key("\x1b", page=5)
        self.assertFalse(view.help_open)

        self.assertNotIn("/experiment", CHAT_COMMANDS)
        self.assertIsNone(view.handle_key(curses.KEY_F2, page=5))
        self.assertEqual(self.enter(view, "/sessions"), "sessions")
        with patch("agent.ui.tui.select_item", return_value=None) as picker:
            show_sessions(None, view)
        self.assertEqual(picker.call_args.args[2], [])
        self.model.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_session_picker_cancels_or_deletes_only_the_selected_profile(self):
        send_message("shared", "默认会话", self.root)
        send_message("shared", "备用会话", self.root, profile="secondary")
        view = ChatView({"profile": "default", "model": None}, self.root)
        view.open_session(next(session for session in list_sessions(self.root) if session.profile == "secondary"))
        screen = Mock()
        screen.getmaxyx.return_value = (24, 80)
        self.model.reset_mock()

        screen.get_wch.side_effect = ["d", "\r", "\x1b"]
        show_sessions(screen, view)
        self.assertEqual(len(list_sessions(self.root)), 2)
        self.assertEqual(view.session_id, "shared")
        self.assertEqual(view.history_profile, "secondary")

        screen.get_wch.side_effect = ["d", curses.KEY_DOWN, "\r", "\x1b"]
        show_sessions(screen, view)
        self.assertEqual([(session.session_id, session.profile) for session in list_sessions(self.root)], [
            ("shared", "default"),
        ])
        self.assertNotEqual(view.session_id, "shared")
        self.assertEqual(view.history_profile, "default")
        self.assertEqual(view.messages, [])
        self.assertEqual(view.status, "已删除会话")
        self.model.assert_not_called()

    def test_model_picker_preserves_history_and_changes_the_next_request(self):
        send_message("thermal", "第一条", self.root)
        options = {"profile": "default", "model": None}
        view = ChatView(options, self.root)
        view.open_session(list_sessions(self.root)[0])
        previous = view.messages.copy()
        self.model.reset_mock()

        self.assertEqual(self.enter(view, "/model"), "model")
        choices = [ChatModelChoice("default", "offline"), ChatModelChoice("secondary", "alternate")]
        with patch("agent.ui.tui.list_chat_models", return_value=choices), patch(
            "agent.ui.tui.select_item", return_value=1
        ):
            show_models(None, view)
        self.assertEqual(view.model_label, "alternate")
        self.assertEqual(view.messages, previous)
        self.model.assert_not_called()

        self.enter(view, "第二条")
        view.pending.result(timeout=3)
        view.receive()
        self.model.assert_called_once_with(
            [*previous, {"role": "user", "content": "第二条"}], profile="secondary", model="alternate",
            emit=ANY,
        )
        self.assertEqual(load_history("thermal", self.root), view.messages)
        self.assertEqual(load_history("thermal", self.root, profile="secondary"), [])

        self.enter(view, "/model another-model")
        self.assertEqual(view.options, {"profile": "secondary", "model": "another-model"})
        self.assertEqual(self.model.call_count, 1)

    def test_session_list_omits_chats_without_completed_turns(self):
        self.model.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "offline"):
            send_message("failed", "未完成的首条消息", self.root)
        self.assertEqual(list_sessions(self.root), [])

    def test_model_choices_load_configured_profiles_and_deduplicate(self):
        env_file = self.root / ".env"
        env_file.write_text(
            "LLM_BASE_URL=https://example.com\nLLM_API_KEY=test\nLLM_MODEL=main\n"
            "LLM_MODELS=main, extra\nLLM_SECONDARY_BASE_URL=https://example.org\n"
            "LLM_SECONDARY_API_KEY=test\nLLM_SECONDARY_MODEL=alternate\n"
            "LLM_INCOMPLETE_MODEL=unconfigured\n",
            encoding="utf-8",
        )
        with patch("agent.llm.config.ENV_FILE", env_file), patch.dict(
            "os.environ", {"LLM_SECONDARY_MODEL": "override"}, clear=True
        ):
            self.assertEqual(list_chat_models(), [
                ChatModelChoice("default", "main"),
                ChatModelChoice("default", "extra"),
                ChatModelChoice("secondary", "override"),
            ])
