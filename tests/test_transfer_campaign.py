"""Decision isolation and telemetry tests. No simulated numbers enter research archives."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.energyplus.catalog import ModelError
from agent.research import transfer_campaign as tc
from agent.research.store import save_json
from agent.research.usage import aggregate_requests, batch_snapshot, turn_counts
from agent.ui.usage_board import render
from agent.ui.web import WorkbenchHandler


def options():
    out = []
    for k, kind, base, unit, values in (("g", tc.GLASS, .5, "1", [.2,.35]), ("r", tc.ROOF, .03, "m", [.075,.1])):
        for n, value in enumerate(values):
            out.append(dict(id=k+str(n), type=kind, parameter=dict(unit=unit, baseline=base, value=value)))
    return out


class TransferTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.space = tc.make_space(options())

    def test_axes_and_constraints(self):
        self.assertEqual(len(self.space), 8)
        self.assertEqual(self.space["g0+r1"], {"shgc_reduction": 1, "thickness_increase": 1})
        for field, value in (("value", .7), ("value", .35), ("unit", "W")):
            data = options()
            data[0]["parameter"][field] = value
            with self.assertRaises(ModelError):
                tc.make_space(data)

    def test_decision_before_read_and_negative_transfer(self):
        revealed = []
        def reveal(k):
            revealed.append(k)
            self.assertEqual(json.loads((self.root/f"{len(revealed)}-decision.json").read_text())["key"], k)
            return {"delta": {"SET": -2}}
        prior = [[dict(key="g0", delta={"SET": -4}), dict(key="r1", delta={"SET": 3})]]
        result = tc.trial(self.space, prior, reveal, 5, 0, journal=self.root)
        self.assertEqual(revealed[0], "r1")
        self.assertEqual(len(set(revealed)), 5)
        self.assertEqual(result["auc"], 0)
        self.assertEqual(result["best"]["key"], "")
        with self.assertRaises(ModelError):
            tc.trial(self.space, prior, reveal, 5, 0, first="bad")

    def test_repeat_blocked_before_reveal(self):
        reveal = Mock(return_value={"delta": {"SET": 1}})
        with patch.object(tc.transfer_policy, "decide", return_value={"key": "g0"}), self.assertRaises(ModelError):
            tc.trial(self.space, [], reveal, 2, 7)
        self.assertEqual(reveal.call_count, 1)

    def test_five_batches_isolated_and_restart_detects_drift(self):
        anchors = ["a", "b", "c"]
        for n, sid in enumerate(anchors):
            folder = tc.study_path(sid)
            folder.mkdir(parents=True)
            save_json(folder/"state.json", {})
            save_json(folder/"contract.json", dict(case=dict(outage_date=f"2026-08-0{n+1}", start_hour="00",
                    zones=["z"], outage_hours=24, resilience_index="SET"), baseline_sha256="same",
                    score_method={}, measure_scope="whole_building", measure_schema=1,
                    weather={}, diagnostic_outputs=[], candidates=options()))
        protocol = dict(anchors=anchors, ids=[o["id"] for o in options()], seed=1, budget=5, design=tc.DESIGN)
        save_json(self.root/"protocol.json", protocol)
        rows = {k: dict(scores={"SET": n}, folder=k, outputs={"eplusout.sql": k})
                for n, k in enumerate(["", *self.space])}
        with patch.object(tc, "panel", return_value=(rows, {"sha256":"receipt"})) as get_panel:
            result = tc.execute(self.root)
            self.assertEqual(get_panel.call_count, 3)
            self.assertEqual([b["rounds"][0]["source_n"] for b in result["batches"]], [0,0,5,0,10])
            self.assertEqual(tc.execute(self.root), result)
            self.assertEqual(tc.learning_review(result)["decision"], "hold")
            save_json(self.root/"B03/2-observation.json", {"changed": True})
            with self.assertRaises(ModelError):
                tc.execute(self.root)
        save_json(self.root/"protocol.json", dict(protocol,budget=10))
        with self.assertRaises(ModelError):
            tc.prepare(self.root, dict(protocol,budget=10))

    def test_changed_receipt_stops_replay(self):
        folder = tc.study_path("a")
        folder.mkdir(parents=True)
        save_json(folder/"state.json", {})
        path = self.root/"workbench/physics/a/run/report.json"
        path.parent.mkdir(parents=True)
        save_json(path, {})
        save_json(self.root/"a.json", dict(path=tc.display_path(path), sha256="bad"))
        with self.assertRaisesRegex(ModelError, "receipt mismatch"):
            tc.panel(self.root, "a", [], 1)

    def test_metering_separates_partial_unknown_and_cached(self):
        data = dict(model_retries=1, simulation_observed_ms={"baseline": 1020}, model_requests=[dict(usage=None)])
        self.assertIsNone(aggregate_requests(data)["input"])
        data["model_requests"].append(dict(usage=dict(input=20, output=7, cached_input=16)))
        row = aggregate_requests(data)
        self.assertEqual((row["input"],row["coverage"],row["requests"],row["simulation_s"]), (20,1,2,1.02))
        self.assertEqual(row["total"], 27)
        self.assertIn("Not reported", render(dict(studies=[dict(row, study="test", title="test",
                      status="completed", rounds=[], elapsed_s=4, output=None)], errors=[])))

    def test_usage_rounds_and_pauses(self):
        folder = self.root / ".studies" / "example"
        folder.mkdir(parents=True)
        save_json(folder / "state.json", dict(study_id="example", title="<test>", rounds=[{"round":1},{"round":2}],
                                              status="completed"))
        events = []
        def add(t, kind, status, **fields):
            events.append(json.dumps(dict(time=f"2026-12-16T12:00:{t:02}Z", kind=kind, status=status, **fields)))
        add(0,"status","preparing")
        add(1,"simulation","queued", stage="baseline", round=1)
        add(5,"simulation","completed", stage="baseline", round=1)
        add(6,"status","ready", round=1)
        add(16,"status","running")
        add(17,"thinking","running", request_id="a", round=1)
        add(18,"model_retry","retrying", request_id="a", round=1)
        add(20,"thinking","completed", request_id="a", round=1, usage=dict(input=10,output=3,cached_input=4))
        add(21,"status","paused")
        add(41,"status","running")
        add(42,"thinking","running", request_id="b", round=2)
        add(45,"thinking","completed", request_id="b", round=2)
        add(46,"thinking","completed", stage="planning_next", request_id="c", round=2, usage=dict(input=5,output=2))
        add(47,"status","completed")
        (folder/"events.jsonl").write_text("\n".join(events)+"\n{")
        data = batch_snapshot()
        item, = data["studies"]
        self.assertEqual((item["elapsed_s"],item["simulation_s"],item["model_s"]), (17,4,6))
        self.assertEqual((item["total"], item["coverage"], item["requests"], item["retries"]), (20,2,3,1))
        self.assertEqual([(r["round"],r["elapsed_s"],r["total"]) for r in item["rounds"]],
                         [(0,6,None),(1,5,13),(2,4,None),(-1,2,7)])
        html = render(data)
        self.assertIn("&lt;test&gt;", html)
        self.assertIn("20 (partial)", html)
        self.assertIn("Round 2", html)
        self.assertNotIn("Codex", html)

    def test_six_round_usage_persistence_and_historical_fallback(self):
        from agent.research.activity import log_event
        from agent.research.outage_study import OutageDriver
        from agent.llm.stream import ModelTurn

        folder = self.root / ".studies" / "six"
        folder.mkdir(parents=True)
        driver = OutageDriver.__new__(OutageDriver)
        driver.folder, driver.cancel_file = folder, folder / ".stop"
        driver.frozen = dict(planner_evidence_version=2, planner=dict(model="test", profile="default"))
        driver.state = dict(study_id="six", status="completed", rounds=[], phase="planning")
        log_event(folder, "status", "", status="preparing")
        log_event(folder, "status", "", status="ready")
        log_event(folder, "status", "", status="running")
        with patch("agent.research.outage_study.open_model") as connect:
            client = connect.return_value.__enter__.return_value
            for i in range(1, 7):
                driver.state["phase"] = "planning"
                client.stream.return_value = ModelTurn("plan", [], [], dict(input=20, output=3) if i == 6 else None)
                driver.ask("plan", "design", dict(index=i))
                driver.state["rounds"].append(dict(round=i))
                driver.state["phase"] = "candidate"
                client.stream.return_value = ModelTurn("review", [], [])
                driver.ask("review", "review", dict(index=i))
            self.assertTrue(all(call.kwargs["meter_usage"] for call in connect.call_args_list))
        log_event(folder, "status", "", status="completed")
        save_json(folder / "state.json", driver.state)
        path = folder / "events.jsonl"
        events = list(map(json.loads, path.read_text().splitlines()))
        self.assertEqual(sum(bool(e.get("estimate")) for e in events), 11)
        for event in events:
            event.pop("estimate", None)  # replay older logs
        path.write_text("".join(json.dumps(e)+"\n" for e in events))
        data = batch_snapshot()
        item, = data["studies"]
        self.assertEqual((item["requests"], item["coverage"], item["estimated_calls"], item["total"]), (12,1,11,23))
        self.assertEqual([r["requests"] for r in item["rounds"]], [0]+[2]*6)
        self.assertEqual(item["estimated_totals"]["total"], sum(
            r["estimated_totals"]["total"] for r in item["rounds"][1:]))
        self.assertTrue(all(r["elapsed_s"] is not None for r in item["rounds"]))
        self.assertIn("≈", render(data))

    def test_turn_delta_and_dashboard(self):
        lines = []
        for second, count in enumerate([10,None,12,12,15]):
            data = {"type":"task_started"}
            if count:
                counters = dict(input_tokens=count*2, cached_input_tokens=count, output_tokens=count, total_tokens=count*3)
                data = dict(type="token_count", info=dict(total_token_usage=counters))
            lines.append(json.dumps(dict(timestamp=f"2026-12-17T00:00:0{second}Z", type="event_msg", payload=data))+"\n")
        result = turn_counts(lines)
        self.assertEqual((result["elapsed_s"],result["total_tokens"],result["cached_input_tokens"]), (3,15,5))
        handler = Mock(path="/api/usage")
        WorkbenchHandler.do_GET(handler)
        handler.reply.assert_called_once_with(200, batch_snapshot())


    def test_retired_workbench_urls(self):
        for path, target in [("/classic", "/#planner"), ("/usage", "/#usage")]:
            handler = Mock(path=path)
            WorkbenchHandler.do_GET(handler)
            handler.send_response.assert_called_once_with(302)
            handler.send_header.assert_called_once_with("Location", target)
        handler = Mock(path="/")
        WorkbenchHandler.do_GET(handler)
        self.assertNotIn(b"/classic", handler.respond.call_args.args[1])
        for path in ("/app.js", "/context.js", "/research.js"):
            handler = Mock(path=path)
            WorkbenchHandler.do_GET(handler)
            self.assertEqual(handler.reply.call_args.args[0], 404)
