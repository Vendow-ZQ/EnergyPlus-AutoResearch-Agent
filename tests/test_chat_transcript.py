import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict
from unittest.mock import ANY, patch

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from agent.sessions.service import send_message
from agent.sessions.store import delete_session, list_sessions, load_history, migrate_legacy_history, transcript_path


class LegacyChatState(TypedDict):
    messages: NotRequired[list[dict[str, str]]]


class ChatTranscriptTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.legacy_database = self.root / "chat.sqlite3"
        self.chat = self.enterContext(patch("agent.sessions.service.run_agent", return_value="回复"))

    def test_complete_turns_append_in_utf8_and_partial_record_is_repaired(self):
        session_id = "../nested/会话"
        send_message(session_id, "第一行\n第二行", self.root)
        path = transcript_path(self.root, session_id)
        committed = path.read_bytes()
        with path.open("ab") as file:
            file.write(b'{"type": "turn", "messages": [')
        self.assertEqual(len(load_history(session_id, self.root)), 2)

        send_message(session_id, "继续", self.root)
        self.assertTrue(path.read_bytes().startswith(committed))
        header, first, second = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(header, {"type": "session", "version": 1, "session_id": session_id})
        self.assertEqual(first["messages"][0]["content"], "第一行\n第二行")
        self.assertEqual(second["messages"][0]["content"], "继续")
        self.assertFalse(self.legacy_database.exists())

    def test_legacy_sessions_convert_once_and_preserve_history_for_continuation(self):
        previous = [{"role": "user", "content": "旧消息"}, {"role": "assistant", "content": "旧回复"}]
        graph = StateGraph(LegacyChatState)
        graph.add_node("respond", lambda _: {"messages": previous})
        graph.add_edge(START, "respond")
        graph.add_edge("respond", END)
        with SqliteSaver.from_conn_string(str(self.legacy_database)) as saver:
            graph.compile(checkpointer=saver).invoke({}, {"configurable": {"thread_id": "historical"}})

        original_database = self.legacy_database.read_bytes()
        self.assertEqual(load_history("historical", self.root), previous)
        self.assertEqual(migrate_legacy_history(self.root), 1)
        self.assertEqual(migrate_legacy_history(self.root), 0)
        self.assertEqual(load_history("historical", self.root), previous)
        self.assertEqual([session.title for session in list_sessions(self.root)], ["旧消息"])

        send_message("historical", "继续", self.root)
        self.chat.assert_called_once_with(
            [*previous, {"role": "user", "content": "继续"}], profile="default", model=None, emit=ANY,
        )
        self.assertEqual(len(load_history("historical", self.root)), 4)
        self.assertEqual(self.legacy_database.read_bytes(), original_database)

    def test_deleted_session_does_not_fall_back_to_legacy_history(self):
        history = [{"role": "user", "content": "旧消息"}, {"role": "assistant", "content": "旧回复"}]
        graph = StateGraph(LegacyChatState)
        graph.add_node("respond", lambda _: {"messages": history})
        graph.add_edge(START, "respond")
        graph.add_edge("respond", END)
        with SqliteSaver.from_conn_string(str(self.legacy_database)) as saver:
            chat = graph.compile(checkpointer=saver)
            for session_id in ("copied", "legacy-only", "keep"):
                chat.invoke({}, {"configurable": {"thread_id": session_id}})

        send_message("copied", "续聊", self.root)
        self.assertTrue(transcript_path(self.root, "copied").is_file())
        self.assertEqual(load_history("legacy-only", self.root), history)
        delete_session("copied", self.root)
        delete_session("legacy-only", self.root)

        self.assertFalse(transcript_path(self.root, "copied").exists())
        self.assertEqual(load_history("copied", self.root), [])
        self.assertEqual(load_history("legacy-only", self.root), [])
        self.assertEqual(load_history("keep", self.root), history)
        self.assertEqual([session.session_id for session in list_sessions(self.root)], ["keep"])

    def test_failed_request_does_not_save_a_turn(self):
        send_message("active", "首轮", self.root)
        path = transcript_path(self.root, "active")
        before = path.read_bytes()
        self.chat.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "offline"):
            send_message("active", "失败的请求", self.root)
        self.assertEqual(path.read_bytes(), before)
