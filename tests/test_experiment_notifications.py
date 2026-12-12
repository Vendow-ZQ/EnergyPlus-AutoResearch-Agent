import json
import os
import unittest
from pathlib import Path
from select import select
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.energyplus import experiment_worker
from agent.events import EXPERIMENT_SUBMITTED
from agent.experiment_hooks import experiment_listener, wake_experiment_listeners
from agent.sessions.experiment_watches import deliver_experiment_notifications
from agent.sessions.service import send_message
from agent.sessions.store import delete_session, experiment_watch_path, list_sessions, load_session, profile_directory
from agent.ui.tui import ChatView


class ExperimentNotificationTest(unittest.TestCase):
    def setUp(self):
        temporary = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = temporary / "sessions"
        self.workspace = temporary / "agent"
        self.result = self.workspace / "workbench/trial/experiments/ab/result.json"
        self.result.parent.mkdir(parents=True)
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.workspace))
        self.enterContext(patch("agent.ui.tui.load_config", side_effect=ValueError("offline test")))
        self.model = self.enterContext(patch("agent.sessions.service.run_agent"))
        self.options = {"profile": "default", "model": None}
        self.write_result("running")

    def write_result(self, status: str, **fields) -> None:
        self.result.write_text(json.dumps({"status": status, "candidate_id": "trial", "experiment_id": "ab", **fields}))

    def accepted(self, *_args, **_kwargs):
        callback = EXPERIMENT_SUBMITTED.get()
        self.assertIsNotNone(callback)
        callback("trial", "ab")
        return "实验已提交。"

    def test_running_chat_receives_and_saves_result_without_a_model_request(self):
        self.model.side_effect = self.accepted
        view = ChatView(self.options, self.root)
        view.draft = "提交对照实验"
        view.submit()
        view.pending.result(timeout=3)
        view.receive()
        self.assertFalse(view.refresh_experiments())
        view.draft = "尚未发送的草稿"

        self.write_result("completed")
        self.assertTrue(view.refresh_experiments())
        self.assertEqual(view.draft, "尚未发送的草稿")
        self.assertIn("实验完成", view.messages[-1]["content"])
        self.assertEqual(view.notification_rows, {2})
        self.assertEqual(view.messages, load_session(view.session_id, self.root).messages)
        self.assertFalse(view.refresh_experiments())
        self.assertEqual(self.model.call_count, 1)

        view.submit()
        view.pending.result(timeout=3)
        view.receive()
        context = self.model.call_args.args[0]
        self.assertIn("实验完成", context[-2]["content"])
        self.assertEqual(len(load_session(view.session_id, self.root).messages), 5)

    def test_worker_wakes_each_listener_after_saving_a_terminal_result(self):
        args = ["experiment_worker", str(self.workspace), "trial", "ab", "/mock/openstudio", str(self.root)]
        with (
            experiment_listener(self.root) as first,
            experiment_listener(self.root) as second,
            patch.object(experiment_worker, "argv", args),
            patch.object(experiment_worker, "run_experiment_worker"),
        ):
            for status in ("completed", "failed", "timed_out", "interrupted"):
                with self.subTest(status=status):
                    self.write_result("running")
                    self.assertEqual(select([first, second], [], [], 0)[0], [])
                    if status == "interrupted":
                        experiment_worker.run_experiment_worker.side_effect = RuntimeError("Solver crashed")
                        with self.assertRaisesRegex(RuntimeError, "Solver crashed"):
                            experiment_worker.main()
                    else:
                        experiment_worker.run_experiment_worker.side_effect = lambda *_: self.write_result(status)
                        experiment_worker.main()
                    self.assertEqual(select([first, second], [], [], 0)[0], [first, second])
                    self.assertEqual(json.loads(self.result.read_text())["status"], status)
                    self.assertEqual(os.read(first, 4096), b"\0")
                    self.assertEqual(os.read(second, 4096), b"\0")

    def test_turn_release_wakes_a_listener_that_was_blocked_by_the_session_lock(self):
        with experiment_listener(self.root) as listener:
            def accepted_and_completed(*args, **kwargs):
                answer = self.accepted(*args, **kwargs)
                self.write_result("completed")
                wake_experiment_listeners(self.root)
                self.assertEqual(os.read(listener, 4096), b"\0")
                self.assertFalse(deliver_experiment_notifications(self.root))
                return answer

            self.model.side_effect = accepted_and_completed
            send_message("locked", "提交实验", self.root)
            self.assertEqual(select([listener], [], [], 0)[0], [listener])
            self.assertEqual(deliver_experiment_notifications(self.root), {("default", "locked")})
            self.assertFalse(deliver_experiment_notifications(self.root))

    def test_reopen_a_session_after_completion_and_deliver_only_once(self):
        self.model.side_effect = self.accepted
        send_message("original", "提交实验", self.root, profile="secondary", api_profile="default")
        self.write_result("timed_out", cases={"baseline": {"status": "completed"}, "candidate": {"status": "timed_out"}},
                          error="Candidate exceeded its time limit.")
        reopened = ChatView(self.options, self.root)
        reopened.open_session(list_sessions(self.root)[0])
        self.assertIn("实验超时", reopened.messages[-1]["content"])
        self.assertIn("候选 超时", reopened.messages[-1]["content"])
        self.assertEqual(load_session("original", self.root, profile="default").messages, [])
        self.assertEqual(len(load_session("original", self.root, profile="secondary").messages), 3)
        self.assertFalse(deliver_experiment_notifications(self.root))

    def test_old_transcript_recovers_the_job_when_opened(self):
        def legacy_call(*_args, emit, **_kwargs):
            emit({"kind": "plan", "text": ('run_energyplus_experiment '
                                          '{"action":"submit","candidate_id":"trial","experiment_id":"ab"}')})
            emit({"kind": "observe", "text": self.result.read_text()})
            return "稍后查询。"

        self.model.side_effect = legacy_call
        send_message("old", "提交实验", self.root)
        self.assertFalse(experiment_watch_path(self.root, "old").exists())
        self.write_result("completed")
        view = ChatView(self.options, self.root)
        view.open_session(list_sessions(self.root)[0])
        self.assertIn("实验完成", view.messages[-1]["content"])
        view.open_session(list_sessions(self.root)[0])
        self.assertEqual(len(view.messages), 3)

    def test_acceptance_survives_a_failed_model_turn_and_session_deletion(self):
        def accepted_then_failed(*args, **kwargs):
            self.accepted(*args, **kwargs)
            raise RuntimeError("Model connection lost")

        self.model.side_effect = accepted_then_failed
        with self.assertRaisesRegex(RuntimeError, "connection lost"):
            send_message("lost-reply", "提交实验", self.root)
        self.assertEqual(load_session("lost-reply", self.root).messages, [])
        self.write_result("failed", error="Solver failed")
        self.assertEqual(deliver_experiment_notifications(self.root), {("default", "lost-reply")})
        self.assertIn("实验失败", load_session("lost-reply", self.root).messages[0]["content"])

        self.model.side_effect = self.accepted
        send_message("deleted", "另一轮", self.root, profile="secondary")
        directory = profile_directory(self.root, "secondary")
        self.assertTrue(experiment_watch_path(directory, "deleted").exists())
        delete_session("deleted", self.root, profile="secondary")
        self.assertFalse(deliver_experiment_notifications(self.root))
        self.assertEqual(load_session("deleted", self.root, profile="secondary").messages, [])
