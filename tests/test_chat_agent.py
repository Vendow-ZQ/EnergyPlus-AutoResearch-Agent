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


EXPECTED_TOOLS = {
    "get_current_time", "get_current_weather", "list_models", "inspect_model", "query_model_objects",
    "read_file", "edit_file", "run_terminal", "create_model_candidate", "run_openstudio", "set_window_glazing",
    "run_energyplus_experiment", "record_retrofit_plan",
    "build_experiment_model", "run_experiment_simulation", "compute_experiment_metrics", "evaluate_retrofit",
    "read_experiment_evidence", "read_research_context", "list_retrofit_options", "build_registered_retrofit",
    "plan_retrofit_experiments", "list_roof_assemblies", "list_wall_assemblies", "list_ventilation_strategies", "list_exterior_shading",
}


def sse(*events):
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=body)


def chunk(delta, finish=None):
    return {
        "id": "completion", "object": "chat.completion.chunk", "model": "mock-model", "created": 1,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def tool_calls(*calls):
    return sse(chunk({"tool_calls": [
        {"index": index, "id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}
        for index, (call_id, name, arguments) in enumerate(calls)
    ]}, "tool_calls"))


class ChatAgentTest(unittest.TestCase):
    def use_endpoint(self, handler, *, api_format="chat_completions", profile="default", **settings):
        config = ModelConfig("https://test.invalid/v1", "test", "mock-model", api_format, profile=profile, **settings)
        client = OpenAI(
            base_url=config.base_url, api_key="test", max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        self.enterContext(patch("agent.llm.client.OpenAI", return_value=client))
        self.enterContext(patch("agent.llm.client.load_config", return_value=config))

    def test_read_timeout_retries_model_step_without_repeating_tool_or_committing_partial_reply(self):
        class StalledStream(httpx.SyncByteStream):
            def __iter__(self):
                yield f"data: {json.dumps(chunk({'content': 'partial reply'}))}\n\n".encode()
                raise httpx.ReadTimeout("stalled in the response body")

        requests = []

        def handler(request):
            requests.append(json.loads(request.content)["messages"])
            if len(requests) == 1:
                return tool_calls(("clock", "get_current_time", "{}"))
            if len(requests) == 2:
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=StalledStream())
            return sse(chunk({"content": "complete reply"}, "stop"))

        self.use_endpoint(handler, request_max_retries=0, stream_max_retries=1)
        root = Path(self.enterContext(TemporaryDirectory()))
        events = []
        with patch("agent.llm.client.sleep"), patch("agent.runtime.chat.execute_tool", return_value={"time": "12:00"}) as tool:
            reply = send_message("reconnect", "核对时间", root, on_event=events.append)
        self.assertEqual(reply, "complete reply")
        self.assertEqual(requests[1], requests[2])
        tool.assert_called_once_with("get_current_time", "{}")
        retry_index = next(i for i, event in enumerate(events) if event["kind"] == "model_retry")
        self.assertEqual(events[retry_index - 1]["text"], "partial reply")
        self.assertEqual(events[retry_index + 1]["text"], "complete reply")
        transcript = load_session("reconnect", root)
        self.assertEqual(transcript.messages[-1]["content"], reply)
        self.assertIn("model_retry", [event["kind"] for event in transcript.activity[1]])

    def test_rate_limit_honors_server_retry_delay_and_uses_request_budget(self):
        attempts = []

        def handler(request):
            attempts.append(request)
            if len(attempts) == 1:
                return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {"code": "rate_limit_exceeded"}})
            return sse(chunk({"content": "done"}, "stop"))

        self.use_endpoint(handler, stream_max_retries=0)
        events = []
        with patch("agent.llm.client.sleep") as wait:
            reply = run_agent([{"role": "user", "content": "test"}], profile="default", model=None, emit=events.append)
        wait.assert_called_once_with(2.0)
        self.assertEqual(reply, "done")
        self.assertEqual(len(attempts), 2)
        self.assertTrue(any(event["kind"] == "model_retry" and "HTTP 429" in event["text"] for event in events))

    def test_incomplete_tool_stream_never_executes_unconfirmed_call(self):
        attempts = []

        def handler(request):
            attempts.append(request)
            return sse(chunk({"tool_calls": [
                {"index": 0, "id": "clock", "type": "function",
                 "function": {"name": "get_current_time", "arguments": "{}"}},
            ]}))

        self.use_endpoint(handler, stream_max_retries=1)
        with patch("agent.llm.client.sleep"), patch("agent.runtime.chat.execute_tool") as tool:
            with self.assertRaisesRegex(RuntimeError, "模型流在完成前断开"):
                run_agent([{"role": "user", "content": "test"}], profile="default", model=None, emit=lambda _: None)
        self.assertEqual(len(attempts), 2)
        tool.assert_not_called()

    def test_permission_and_exhausted_quota_errors_return_without_retry(self):
        for status, code in ((403, "team_model_access_denied"), (429, "insufficient_quota")):
            with self.subTest(status=status), patch("agent.llm.client.sleep") as wait:
                self.use_endpoint(lambda _: httpx.Response(status, json={"error": {"code": code, "type": code}}))
                with self.assertRaisesRegex(RuntimeError, f"HTTP {status}"):
                    run_agent([{"role": "user", "content": "test"}], profile="default", model=None, emit=lambda _: None)
                wait.assert_not_called()

    def test_optional_usage_trailer_is_counted(self):
        from agent.llm.client import open_model

        def handler(request):
            self.assertEqual(json.loads(request.content)["stream_options"], {"include_usage": True})
            return sse(dict(chunk({"content": "done"}, "stop"), usage={"prompt_tokens": 91}),
                       dict(chunk({}), choices=[]), dict(chunk({}), choices=[], usage={
                "completion_tokens": 8,
                "prompt_tokens_details": {"cached_tokens": 60}}))

        self.use_endpoint(handler, stream_usage=True)
        with open_model("default") as client:
            turn = client.stream([{"role": "user", "content": "test"}], lambda _: None, tools=())
        self.assertEqual(turn.usage, {"input": 91, "output": 8, "cached_input": 60})
        self.assertEqual(turn.text, "done")

    def test_terminal_sse_event_completes_without_waiting_for_connection_close(self):
        terminal_events = {
            "chat_completions": chunk({"content": "done"}, "stop"),
            "responses": {"type": "response.completed", "response": {"output": [
                {"type": "message", "id": "answer", "role": "assistant",
                 "content": [{"type": "output_text", "text": "done"}]},
            ]}},
        }
        for api_format, terminal in terminal_events.items():
            with self.subTest(api_format=api_format):
                class TerminalThenStall(httpx.SyncByteStream):
                    def __iter__(self):
                        yield f"data: {json.dumps(terminal)}\n\n".encode()
                        raise AssertionError("must stop reading after the terminal event")

                self.use_endpoint(lambda _: httpx.Response(200, stream=TerminalThenStall()), api_format=api_format)
                self.assertEqual(run_agent([{"role": "user", "content": "test"}], profile="default",
                                           model=None, emit=lambda _: None), "done")

    def test_retrofit_proposal_is_saved_and_retrieved_in_another_chat(self):
        workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        model_root = workspace / "models"
        entry = model_root / "building/v1/design.epJSON"
        entry.parent.mkdir(parents=True)
        entry.write_text(json.dumps({"WindowMaterial:SimpleGlazingSystem": {
            "Existing": {"u_factor": 5.8, "solar_heat_gain_coefficient": 0.7},
        }}), encoding="utf-8")
        self.enterContext(patch("agent.workspace.AGENT_ROOT", workspace))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", model_root))
        identity = {"model_id": "building", "revision": "v1"}
        reference = {**identity, "plan_id": "glazing"}
        plan = {"objective": "降低窗区夏季过热", "measures": [{
            "title": "更换玻璃", "target": "Existing 玻璃",
            "change": "试设 SHGC 0.35（无量纲）",
            "rationale": "降低入射太阳得热，复查冬季影响",
            "verification": "同天气和运行期对比 28 °C 以上的过热小时数",
            "evidence": [{"view": "solver", "observation": "现有 SHGC 为 0.7"}],
        }]}
        requests = []

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            step = len(requests)
            if step == 1:
                self.assertIn("record_retrofit_plan", body["messages"][0]["content"])
                return tool_calls(("query", "query_model_objects", json.dumps({
                    **identity, "view": "solver", "name": "Existing",
                })))
            if step == 2:
                query = json.loads(body["messages"][-1]["content"])
                plan["measures"][0]["evidence"][0]["object_id"] = query["objects"][0]["id"]
                return tool_calls(("save", "record_retrofit_plan", json.dumps({
                    **reference, "action": "save", "plan": plan,
                })))
            if step == 3:
                result = json.loads(body["messages"][-1]["content"])
                self.assertEqual(result["status"], "saved")
                return sse(chunk({"content": result["record_path"]}), chunk({}, "stop"))
            if step == 4:
                return tool_calls(("get", "record_retrofit_plan", json.dumps({**reference, "action": "get"})))
            result = json.loads(body["messages"][-1]["content"])["record"]
            self.assertEqual(result["plan"], plan)
            self.assertEqual(result["validation_status"], "untested")
            return sse(chunk({"content": result["plan"]["objective"]}), chunk({}, "stop"))

        self.use_endpoint(handler)
        root = workspace / "sessions"
        path = send_message("prepare", "读取模型，提出并保存改造策略", root)
        self.assertTrue((workspace / path).is_file())
        self.use_endpoint(handler)
        self.assertEqual(send_message("review", "读取先前的 glazing 改造方案", root), plan["objective"])

        def call(**values):
            return execute_tool("record_retrofit_plan", json.dumps(values))

        self.assertEqual(call(**identity, action="list")["plan_ids"], ["glazing"])
        self.assertEqual(call(**reference, action="save", plan=plan)["status"], "already_saved")
        saved = (workspace / path).read_bytes()
        plan["objective"] = "不同目标"
        self.assertIn("different contents", call(**reference, action="save", plan=plan)["error"])
        self.assertEqual((workspace / path).read_bytes(), saved)
        plan["measures"][0]["evidence"][0]["object_id"] = "Missing"
        self.assertIn("not found in the solver input", call(**identity, plan_id="invalid", action="save", plan=plan)["error"])
        self.assertEqual(call(**identity, action="list")["plan_ids"], ["glazing"])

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
        self.assertEqual({tool["function"]["name"] for tool in requests[0]["tools"]}, EXPECTED_TOOLS)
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
        self.assertEqual({tool["name"] for tool in requests[0]["tools"]}, EXPECTED_TOOLS)
        output = requests[1]["input"][-1]
        self.assertEqual((output["type"], output["call_id"]), ("function_call_output", "call_time"))
        self.assertEqual(json.loads(output["output"])["timezone"], "Asia/Shanghai")
        self.assertEqual([event["text"] for event in events if event["kind"] == "summary"], ["Look up UTC."])
        self.assertEqual([event["text"] for event in events if event["kind"] == "answer_delta"], ["Done", "."])

    def test_model_query_returns_local_evidence_through_chat(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", root))
        folder = root / "test-building" / "v1"
        folder.mkdir(parents=True)
        (folder / "model.epJSON").write_text(json.dumps({"Zone": {"Dorm": {"multiplier": 3}}}))

        def handler(request):
            messages = json.loads(request.content)["messages"]
            if messages[-1]["role"] == "user":
                return sse(chunk({"tool_calls": [{
                    "index": 0, "id": "call_ep", "type": "function",
                    "function": {"name": "query_model_objects", "arguments": json.dumps({
                        "model_id": "test-building", "revision": "v1", "object_type": "Zone", "name": "Dorm",
                    })},
                }]}, "tool_calls"))
            source = json.loads(messages[-1]["content"])
            self.assertEqual(source["source"]["file"], "model.epJSON")
            fields = {item["field"]: item for item in source["objects"][0]["fields"]}
            return sse(chunk({"content": f"Multiplier {fields['multiplier']['value']}"}, "stop"))

        self.use_endpoint(handler)
        events = []
        answer = send_message("test", "Read the Dorm zone", root / "sessions", on_event=events.append)
        self.assertEqual(answer, "Multiplier 3")
        self.assertTrue(any(event["kind"] == "observe" and "model.epJSON" in event["text"] for event in events))

    def test_tool_time_budget_finishes_and_saves_tool_results(self):
        self.enterContext(patch.dict("os.environ", {"AGENT_TOOL_TIME_LIMIT_SECONDS": "5"}))
        for api_format in ("chat_completions", "responses"):
            for outcome in ("answer", "extra_call", "empty_answer", "http_error"):
                with self.subTest(api_format=api_format, outcome=outcome):
                    requests = []
                    key = "input" if api_format == "responses" else "messages"
                    now = 0.0

                    def execute_until_deadline(name, arguments):
                        nonlocal now
                        now = 5.0
                        return execute_tool(name, arguments)

                    def handler(request):
                        body = json.loads(request.content)
                        requests.append(body)
                        round_number = len(requests)
                        instructions = body[key][0]["content"]
                        self.assertEqual(instructions.count("Reason in English"), 1)
                        self.assertIn("natural-language JSON values", instructions)
                        self.assertIn("EnergyPlus AutoResearch Agent", instructions)
                        if round_number == 2:
                            self.assertEqual(body["tool_choice"], "none")
                            self.assertIn("Tool execution has stopped for this turn", instructions)
                            call_id_key = "call_id" if api_format == "responses" else "tool_call_id"
                            self.assertEqual(body[key][-1][call_id_key], "call_1")
                            if outcome == "http_error":
                                return httpx.Response(400, json={"error": {"message": "Unsupported option"}})
                            if outcome != "extra_call":
                                answer = "I summarized the available tool results." if outcome == "answer" else ""
                                if api_format == "responses":
                                    return sse({"type": "response.completed", "response": {"output": [
                                        {"type": "message", "role": "assistant",
                                         "content": [{"type": "output_text", "text": answer}]},
                                    ]}})
                                return sse(chunk({"content": answer}, "stop"))

                        call_id = f"call_{round_number}"
                        if api_format == "responses":
                            return sse({"type": "response.completed", "response": {"output": [
                                {"type": "function_call", "call_id": call_id,
                                 "name": "get_current_time", "arguments": "{}"},
                            ]}})
                        return tool_calls((call_id, "get_current_time", "{}"))

                    self.use_endpoint(handler, api_format=api_format)
                    with (
                        TemporaryDirectory() as directory,
                        patch("agent.runtime.chat.monotonic", side_effect=lambda: now),
                        patch("agent.runtime.chat.execute_tool", side_effect=execute_until_deadline),
                    ):
                        root = Path(directory)
                        answer = send_message("limit", "用工具核对。", root)
                        transcript = load_session("limit", root)
                    self.assertEqual(len(requests), 2)
                    if outcome == "answer":
                        self.assertEqual(answer, "I summarized the available tool results.\n\nTool use reached the 5-second time limit.")
                    else:
                        self.assertIn("The analysis is incomplete", answer)
                        self.assertIn("available tool results", answer)
                    self.assertEqual(transcript.messages[-1]["content"], answer)
                    self.assertEqual(
                        sum(event["kind"] == "observe" for event in transcript.activity[1]), 1,
                    )

    def test_deadline_during_batch_returns_an_output_for_every_call(self):
        self.enterContext(patch.dict("os.environ", {"AGENT_TOOL_TIME_LIMIT_SECONDS": "5"}))
        requests = []
        now = 0.0

        def execute_until_deadline(name, arguments):
            nonlocal now
            now = 6.0
            return execute_tool(name, arguments)

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            if len(requests) == 1:
                return tool_calls(*[(f"clock_{number}", "get_current_time", "{}") for number in range(3)])
            self.assertEqual(body["tool_choice"], "none")
            results = body["messages"][-3:]
            self.assertEqual([result["tool_call_id"] for result in results], ["clock_0", "clock_1", "clock_2"])
            self.assertIn("datetime", json.loads(results[0]["content"]))
            self.assertTrue(all(json.loads(result["content"])["status"] == "not_executed" for result in results[1:]))
            return sse(chunk({"content": "I checked the time once."}, "stop"))

        self.use_endpoint(handler)
        self.enterContext(patch("agent.runtime.chat.monotonic", side_effect=lambda: now))
        self.enterContext(patch("agent.runtime.chat.execute_tool", side_effect=execute_until_deadline))
        events = []
        answer = run_agent([{"role": "user", "content": "核对时间"}], profile="default", model=None, emit=events.append)
        self.assertEqual(len(requests), 2)
        self.assertEqual(sum(event["kind"] == "execute" for event in events), 1)
        self.assertIn("reached the 5-second time limit", answer)

    def test_new_evidence_can_continue_beyond_the_previous_round_and_call_limits(self):
        self.enterContext(patch("agent.runtime.chat.monotonic", return_value=0.0))
        requests = []

        def handler(request):
            body = json.loads(request.content)
            self.assertNotIn("tool_choice", body)
            round_index = len(requests)
            requests.append(body)
            if round_index == 13:
                return sse(chunk({"content": "已读取全部相关页。"}, "stop"))
            return tool_calls(*[
                (f"query_{offset}", "query_model_objects", json.dumps({"model_id": "sample", "offset": offset}))
                for offset in range(round_index * 4, (round_index + 1) * 4)
            ])

        self.use_endpoint(handler)
        evidence = self.enterContext(patch("agent.runtime.chat.execute_tool", side_effect=lambda _name, arguments: {
            "offset": json.loads(arguments)["offset"],
        }))
        answer = run_agent([{"role": "user", "content": "读取建筑"}], profile="default", model=None, emit=lambda _: None)
        self.assertEqual(answer, "已读取全部相关页。")
        self.assertEqual(len(requests), 14)
        self.assertEqual(evidence.call_count, 52)

    def test_repeated_reads_reference_original_and_a_new_page_resets_the_counter(self):
        pages = [
            '{"model_id":"sample","offset":0}',
            '{"offset": 0, "model_id": "sample"}',
            '{"model_id":"sample","offset":10}',
            '{"offset": 0, "model_id": "sample"}',
            '{"model_id":"sample","offset":10}',
        ]
        requests = []

        def handler(request):
            body = json.loads(request.content)
            index = len(requests)
            requests.append(body)
            if index < len(pages):
                self.assertNotIn("tool_choice", body)
                return tool_calls((f"query_{index}", "query_model_objects", pages[index]))
            self.assertEqual(body["tool_choice"], "none")
            results = [json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"]
            self.assertEqual([result.get("original_call_id") for result in results], [None, "query_0", None, "query_0", "query_2"])
            self.assertEqual([result.get("offset") for result in results], [0, None, 10, None, None])
            return sse(chunk({"content": "已读取两页。"}, "stop"))

        self.use_endpoint(handler)
        evidence = self.enterContext(patch("agent.runtime.chat.execute_tool", side_effect=lambda _name, arguments: {
            "offset": json.loads(arguments)["offset"],
        }))
        answer = run_agent([{"role": "user", "content": "读取建筑"}], profile="default", model=None, emit=lambda _: None)
        self.assertEqual(len(requests), 6)
        self.assertEqual(evidence.call_count, 2)
        self.assertIn("returning no new information", answer)

    def test_same_observation_with_different_arguments_leads_to_wrapup(self):
        for result in ({"objects": []}, {"error": "Model unavailable"}):
            with self.subTest(result=result):
                requests = []

                def handler(request):
                    body = json.loads(request.content)
                    index = len(requests)
                    requests.append(body)
                    if index == 3:
                        self.assertEqual(body["tool_choice"], "none")
                        return sse(chunk({"content": "目前无更多证据。"}, "stop"))
                    self.assertNotIn("tool_choice", body)
                    return tool_calls((f"query_{index}", "query_model_objects", json.dumps({"offset": index})))

                self.use_endpoint(handler)
                with patch("agent.runtime.chat.execute_tool", return_value=result) as execute:
                    answer = run_agent(
                        [{"role": "user", "content": "读取建筑"}], profile="default", model=None, emit=lambda _: None,
                    )
                self.assertIn("returning no new information", answer)
                self.assertEqual(execute.call_count, 3)

    def test_repeated_background_status_without_new_information_wraps_up(self):
        requests = []

        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            if len(requests) == 4:
                self.assertEqual(body["tool_choice"], "none")
                return sse(chunk({"content": "后台计算仍在运行。"}, "stop"))
            self.assertNotIn("tool_choice", body)
            return tool_calls((f"status_{len(requests)}", "run_openstudio",
                               '{"action":"status","candidate_id":"test","run_id":"run"}'))

        self.use_endpoint(handler)
        with patch("agent.runtime.chat.execute_tool", return_value={"status": "running"}) as execute:
            answer = run_agent([{"role": "user", "content": "检查仿真"}], profile="default", model=None, emit=lambda _: None)
        self.assertIn("后台计算仍在运行", answer)
        self.assertEqual(execute.call_count, 3)

    def test_model_error_after_tool_execution_keeps_saved_evidence(self):
        def handler(request):
            if json.loads(request.content)["messages"][-1]["role"] == "user":
                return tool_calls(("clock", "get_current_time", "{}"))
            return httpx.Response(400, json={"error": {"message": "Test error"}})

        self.use_endpoint(handler)
        root = Path(self.enterContext(TemporaryDirectory()))
        answer = send_message("partial", "核对时间", root)
        session = load_session("partial", root)
        self.assertIn("The analysis is incomplete", answer)
        self.assertIn("HTTP 400", answer)
        self.assertEqual(session.messages[-1]["content"], answer)
        self.assertIn("datetime", session.activity[1][-1]["text"])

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

    def test_tui_can_execute_and_save_an_openstudio_tool_result(self):
        def handler(request):
            messages = json.loads(request.content)["messages"]
            if messages[-1]["role"] == "user":
                return tool_calls(("check_openstudio", "run_openstudio", '{"action":"version"}'))
            self.assertEqual(json.loads(messages[-1]["content"])["version"], "3.11.0-test")
            return sse(chunk({"content": "OpenStudio 3.11.0-test"}, "stop"))

        self.use_endpoint(handler)
        root = Path(self.enterContext(TemporaryDirectory()))
        with (
            patch("agent.energyplus.simulation.resolve_openstudio", return_value=Path("/mock/openstudio")),
            patch("agent.energyplus.simulation.subprocess.run") as command,
        ):
            command.return_value.returncode = 0
            command.return_value.stdout = "3.11.0-test\n"
            view = ChatView({"profile": "default", "model": "mock-model"}, root)
            view.draft = "检查 OpenStudio 版本"
            view.submit()
            self.assertEqual(view.pending.result(timeout=3), "OpenStudio 3.11.0-test")
            view.receive()
        self.assertEqual(view.messages[-1]["content"], "OpenStudio 3.11.0-test")
        self.assertTrue(any("3.11.0-test" in event["text"] for event in view.activity[1]))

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
                    instruction, question = body[message_key]
                    self.assertEqual(instruction["role"], "system")
                    self.assertIn("Reason in English", instruction["content"])
                    self.assertIn("Write all generated prose in English", instruction["content"])
                    self.assertEqual(question, {"role": "user", "content": "请回复 PONG"})
                    self.assertNotIn("tools", body)
                    self.assertFalse(body.get("stream"))
                    return httpx.Response(200, json=payload)

                self.use_endpoint(handler, api_format=api_format)
                stdout = io.StringIO()
                with patch.object(sys, "argv", ["agent", "ask", "--profile", "secondary", "请回复 PONG"]), redirect_stdout(stdout):
                    self.assertEqual(main(), 0)
                self.assertEqual(stdout.getvalue(), "PONG\n")

    def test_secondary_401_reports_which_profile_to_fix_without_echoing_the_response(self):
        self.use_endpoint(
            lambda request: httpx.Response(401, json={"error": {"message": "raw provider response"}}),
            api_format="responses", profile="secondary",
        )
        with self.assertRaises(RuntimeError) as failure:
            run_agent([{"role": "user", "content": "ping"}], profile="secondary", model=None, emit=lambda event: None)
        diagnostic = str(failure.exception)
        self.assertIn("HTTP 401", diagnostic)
        self.assertIn("LLM_SECONDARY_API_KEY", diagnostic)
        self.assertIn("LLM_SECONDARY_BASE_URL", diagnostic)
        self.assertNotIn("raw provider response", diagnostic)

    def test_time_tool_checks_timezone_arguments(self):
        self.assertEqual(execute_tool("get_current_time", "{}")["timezone"], "Asia/Shanghai")
        for invalid in ('{"timezone":"../zone"}', '{"timezone":"Missing/Zone"}', '{"timezone":1}', '[]'):
            with self.subTest(invalid=invalid):
                self.assertIn("error", execute_tool("get_current_time", invalid))
        self.assertIn("error", execute_tool("not_registered", "{}"))
