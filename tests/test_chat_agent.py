import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import httpx
from openai import OpenAI

from agent.llm.config import ModelConfig
from agent.runtime.chat import run_agent
from agent.sessions.service import send_message
from agent.sessions.store import list_sessions, load_session, transcript_path
from agent.tools.registry import execute_tool
from agent.ui.cli import main
from agent.ui.tui import ChatView


def sse(*events):
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=body)


def chunk(delta, finish=None):
    return {
        "id": "completion", "object": "chat.completion.chunk", "model": "mock-model", "created": 1,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


class ChatAgentTest(unittest.TestCase):
    def use_endpoint(self, handler, *, api_format="chat_completions"):
        config = ModelConfig("https://test.invalid/v1", "test", "mock-model", api_format)
        client = OpenAI(
            base_url=config.base_url, api_key="test",
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        self.enterContext(patch("agent.llm.client.OpenAI", return_value=client))
        self.enterContext(patch("agent.llm.client.load_config", return_value=config))

    def test_completion_stream_replays_tool_call_and_saves_reasoning_and_progress(self):
        requests = []

        def handler(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return sse(
                    chunk({"reasoning_content": "Time is "}),
                    chunk({"reasoning_content": "available via the tool."}),
                    chunk({"tool_calls": [{
                        "index": 0, "id": "call_time", "type": "function",
                        "function": {"name": "get_current_time", "arguments": '{"time'},
                    }]}),
                    chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'zone":"UTC"}'}}]}, "tool_calls"),
                )
            result = json.loads(requests[1]["messages"][-1]["content"])
            date, time = result["datetime"][:10], result["datetime"][10:]
            return sse(chunk({"content": date}), chunk({"content": time}), chunk({}, "stop"))

        self.use_endpoint(handler)
        root = Path(self.enterContext(TemporaryDirectory()))
        events = []
        answer = send_message("clock", "UTC now?", root, on_event=events.append)
        self.assertEqual({tool["function"]["name"] for tool in requests[0]["tools"]}, {
            "get_current_time", "get_current_weather",
        })
        assistant, tool = requests[1]["messages"][-2:]
        self.assertEqual(assistant["reasoning_content"], "Time is available via the tool.")
        self.assertEqual(assistant["tool_calls"][0]["function"]["arguments"], '{"timezone":"UTC"}')
        self.assertEqual(tool["tool_call_id"], "call_time")
        self.assertEqual(json.loads(tool["content"]), {"timezone": "UTC", "datetime": answer})
        self.assertEqual(datetime.fromisoformat(answer).utcoffset(), timedelta(0))
        self.assertEqual([event["kind"] for event in events], [
            "status", "reasoning", "reasoning", "plan", "execute", "observe", "status", "answer_delta", "answer_delta",
        ])
        self.assertEqual("".join(event["text"] for event in events if event["kind"] == "answer_delta"), answer)
        transcript = load_session("clock", root)
        self.assertEqual(transcript.activity[1][0]["text"], "Time is available via the tool.")
        self.assertEqual([event["kind"] for event in transcript.activity[1]], ["reasoning", "plan", "execute", "observe"])
        view = ChatView({"profile": "default", "model": "mock-model"}, root)
        view.open_session(list_sessions(root)[0])
        self.assertEqual(view.activity, transcript.activity)

    def test_responses_stream_keeps_summary_and_replays_function_output(self):
        requests = []

        def handler(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return sse(
                    {"type": "response.reasoning_summary_text.delta", "delta": "Look up UTC."},
                    {"type": "response.completed", "response": {"output": [
                        {"type": "reasoning", "id": "reasoning", "summary": [{"type": "summary_text", "text": "Look up UTC."}]},
                        {"type": "function_call", "call_id": "call_time", "name": "get_current_time", "arguments": "{}"},
                    ]}},
                )
            return sse(
                {"type": "response.output_text.delta", "delta": "Done"},
                {"type": "response.output_text.delta", "delta": "."},
                {"type": "response.completed", "response": {"output": [
                    {"type": "message", "id": "msg", "role": "assistant",
                     "content": [{"type": "output_text", "text": "Done."}]},
                ]}},
            )

        self.use_endpoint(handler, api_format="responses")
        events = []
        self.assertEqual(run_agent([{"role": "user", "content": "Time?"}], profile="default", model=None, emit=events.append), "Done.")
        self.assertEqual(requests[0]["reasoning"]["summary"], "auto")
        self.assertEqual({tool["name"] for tool in requests[0]["tools"]}, {"get_current_time", "get_current_weather"})
        output = requests[1]["input"][-1]
        self.assertEqual((output["type"], output["call_id"]), ("function_call_output", "call_time"))
        self.assertEqual(json.loads(output["output"])["timezone"], "Asia/Shanghai")
        self.assertEqual([event["text"] for event in events if event["kind"] == "summary"], ["Look up UTC."])
        self.assertEqual([event["text"] for event in events if event["kind"] == "answer_delta"], ["Done", "."])

    def test_tui_keeps_one_answer_when_streaming_finishes_after_a_tool(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        preview_ready = Event()
        finish = Event()

        def run_agent(_messages, *, emit, **options):
            emit({"kind": "answer_delta", "text": "Let me check."})
            emit({"kind": "plan", "text": "get_current_time"})
            emit({"kind": "observe", "text": "12:00 UTC"})
            emit({"kind": "answer_delta", "text": "It is "})
            preview_ready.set()
            if not finish.wait(timeout=3):
                raise TimeoutError("Timed out waiting for the preview check.")
            emit({"kind": "answer_delta", "text": "12:00 UTC."})
            return "It is 12:00 UTC."

        with patch("agent.sessions.service.run_agent", side_effect=run_agent):
            view = ChatView({"profile": "default", "model": "mock-model"}, root)
            view.draft = "Time?"
            view.submit()
            pending = view.pending
            try:
                self.assertTrue(preview_ready.wait(timeout=3))
                view.receive()
                self.assertFalse(pending.done())
                self.assertEqual(view.active_reply, ["It is "])
                self.assertFalse(transcript_path(root, view.session_id).exists())
            finally:
                finish.set()
            self.assertEqual(pending.result(timeout=3), "It is 12:00 UTC.")
            view.receive()
        self.assertEqual(view.active_reply, [])
        expected = [{"role": "user", "content": "Time?"}, {"role": "assistant", "content": "It is 12:00 UTC."}]
        self.assertEqual(view.messages, expected)
        self.assertEqual(load_session(view.session_id, root).messages, expected)

    def test_ask_uses_the_profile_api_format_without_tools(self):
        for api_format, endpoint, message_key, payload in (
            ("chat_completions", "/v1/chat/completions", "messages", {
                "choices": [{"message": {"role": "assistant", "content": "PONG"}}],
            }),
            ("responses", "/v1/responses", "input", {
                "status": "completed", "output": [
                    {"type": "message", "role": "assistant",
                     "content": [{"type": "output_text", "text": "PONG"}]},
                ],
            }),
        ):
            with self.subTest(api_format=api_format):
                def handler(request):
                    self.assertEqual(request.url.path, endpoint)
                    body = json.loads(request.content)
                    self.assertEqual(body[message_key], [{"role": "user", "content": "ping"}])
                    self.assertNotIn("tools", body)
                    self.assertFalse(body.get("stream"))
                    return httpx.Response(200, json=payload)

                self.use_endpoint(handler, api_format=api_format)
                stdout = io.StringIO()
                with patch.object(sys, "argv", ["agent", "ask", "--profile", "secondary", "ping"]), redirect_stdout(stdout):
                    self.assertEqual(main(), 0)
                self.assertEqual(stdout.getvalue(), "PONG\n")

    def test_time_tool_checks_timezone_arguments(self):
        self.assertEqual(execute_tool("get_current_time", "{}")["timezone"], "Asia/Shanghai")
        for invalid in ('{"timezone":"../zone"}', '{"timezone":"Missing/Zone"}', '{"timezone":1}', '[]'):
            with self.subTest(invalid=invalid):
                self.assertIn("error", execute_tool("get_current_time", invalid))
        self.assertIn("error", execute_tool("not_registered", "{}"))
