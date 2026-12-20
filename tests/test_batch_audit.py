import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from agent.llm.stream import ModelTurn
from agent.research.activity import log_event
from agent.research.batch_audit import context_digest, event_summary, verify_round
from agent.research.outage_study import OutageDriver, OutageSettings, create_batch, extend_batch
from agent.research.retrofit_options import planner_history
from agent.research.store import save_json
from agent.ui.web import batches, batch_view
from agent.workspace import candidate_lock


class BatchAuditTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.folder = self.root / ".studies" / "pilot"
        self.folder.mkdir(parents=True)
        self.settings = dict(model_id="dorm", revision="v1", weather_id="weather", outage_date="2026-08-09",
                             zones=["ZONE"], resilience_index="SET", max_rounds=10)

    def test_budget_checked_before_publication(self):
        self.assertEqual(OutageSettings.model_validate(self.settings).max_rounds, 10)
        for invalid in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                OutageSettings.model_validate({**self.settings, "max_rounds": invalid})
        names = "agent.research.outage_study."
        models = [{"model_id": "dorm", "revision": "v1", "weather_id": "weather"}]
        weather = {"weather": (None, {"start": "2026-07-01", "end": "2026-09-30"})}
        for name, value in [("inventory", (models, weather)), ("get_model", None),
                            ("selectable_zones", ["ZONE"]), ("tree_digest", "hash"), ("diagnostic_outputs", []),
                            ("compatible_scenario", True)]:
            self.enterContext(patch(names + name, return_value=value))
        self.enterContext(patch(names + "snapshot_with_weather")).return_value.describe.return_value = {}
        self.enterContext(patch(names + "input_path")).return_value[0].relative_to.return_value.as_posix.return_value = "model.osm"
        options = [{"id": str(n), "type": "window_glazing", "target": {"scope": "whole_building"}} for n in range(9)]
        self.enterContext(patch(names + "frozen_options", return_value=options))
        with self.assertRaisesRegex(ValueError, "9 个不同"):
            create_batch(self.settings)
        self.assertEqual(list(self.folder.parent.iterdir()), [self.folder])
        options.append(options[0])
        with self.assertRaisesRegex(ValueError, "重复编号"):
            create_batch(self.settings)
        options[-1] = {**options[0], "id": "9"}
        identity = create_batch({**self.settings, "title": "旧标题", "description": "Transfer validation · Aug 16"})
        folder = self.folder.parent / identity
        state = json.loads((folder / "state.json").read_text())
        self.assertEqual(state["title"], identity)
        self.assertRegex(identity, r"^\d{14}$")
        self.assertEqual(state["description"], "Transfer validation · Aug 16")
        case = json.loads((folder / "contract.json").read_text())["case"]
        self.assertNotIn("description", case)
        self.assertIsNone(case["title"])
        self.assertEqual(state["max_rounds"], 10)
        save_json(folder / "state.json", {**state, "status": "cancelled", "baseline_status": "ready"})
        with self.assertRaises(ValueError):
            extend_batch(identity, 11)
        extend_batch(identity, 10)
        self.assertEqual(json.loads((folder / "state.json").read_text())["max_rounds"], 10)

    def test_planner_inputs_versioned_and_correlated_by_request(self):
        driver = OutageDriver.__new__(OutageDriver)
        driver.folder = self.folder
        driver.cancel_file = self.folder / ".stop"
        driver.state = {"rounds": [{"round": 1}], "phase": "planning"}
        driver.frozen = {"planner": {"profile": "test", "model": "test"}}
        evidence = {"history": [{"round": 1, "metrics": [2]}]}
        with patch("agent.research.outage_study.open_model") as model:
            stream = model.return_value.__enter__.return_value.stream
            stream.return_value = ModelTurn("answer", [], [])
            driver.ask("test", "directions", evidence)
            self.assertFalse((self.folder / "requests").exists())
            driver.frozen["planner_evidence_version"] = 2
            driver.ask("test", "directions", evidence)
            sent = json.loads(stream.call_args.args[0][1]["content"])
            self.assertEqual(stream.call_args.kwargs["tools"], ())
        events = [json.loads(line) for line in (self.folder / "events.jsonl").read_text().splitlines()]
        request = next(e for e in reversed(events) if e.get("status") == "running")
        self.assertEqual(request["history_rounds"], [1])
        saved = json.loads((self.folder / "requests" / (request["request_id"] + ".json")).read_text())
        self.assertEqual(saved["evidence"], sent)
        self.assertEqual(sent, evidence)

    def test_older_feedback_preserves_deltas_without_repeating_narratives_or_builds(self):
        item = {"parameter": {"name": "shgc", "value": 0.2, "unit": "1", "baseline": 0.3},
                "assessment": "assessment", "metrics": [{"id": "metric", "baseline": 10, "delta": -3}],
                "physical_evidence": {"outputs": [{"key": "window", "changed_hours": 12, "baseline": {}}]},
                "annual": {"build": {"id": "build"}, "metrics": [{"delta": 3}]}, "evaluation": "proof"}
        prior = [dict(item, round=n) for n in (1, 2)]
        first, latest = planner_history(prior, compact=True)
        self.assertEqual(planner_history(prior), prior)
        self.assertNotIn("assessment", first)
        self.assertNotIn("build", latest["annual"])
        self.assertEqual(latest["assessment"], "assessment")
        self.assertEqual(first["metrics"], [{"id": "metric", "delta": -3}])
        self.assertEqual(first["evaluation"], "proof")
        self.assertEqual(first["physical_evidence"]["outputs"][0]["changed_hours"], 12)

    def test_activity_counts_dispatch_not_output_or_progress(self):
        for number in range(1, 4):
            args = dict(round=number, stage="planning_next" if number == 3 else "candidate", call_id=str(number))
            log_event(self.folder, "tool", "save", action="call", payload={"value": min(2, number)}, **args)
            log_event(self.folder, "tool", "save", action="error" if number == 2 else "result", **args)
            log_event(self.folder, "simulation", "progress", status="running")
        log_event(self.folder, "thinking", "select", request_id="A", status="running", history_rounds=[1])
        log_event(self.folder, "model_retry", "select", request_id="A")
        log_event(self.folder, "thinking", "select", request_id="A", status="completed", duration_ms=124)
        report = event_summary(self.folder / "events.jsonl")
        self.assertEqual(report["calls_by_stage"], {"candidate": 2, "planning_next": 1})
        self.assertEqual(report["tool_calls"], {"save": 3})
        self.assertEqual(report["tool_errors"], [{"round": 2, "tool": "save"}])
        self.assertEqual(report["repeat_payloads"], [{"round": 3, "tool": "save"}])
        self.assertEqual(report["model_retries"], 1)
        self.assertEqual(len(report["model_requests"]), 1)
        self.assertEqual(report["model_requests"][0]["history_rounds"], [1])

    def test_interrupted_driver_does_not_hide_live_worker_or_rewrite_state(self):
        state = dict(study_id="pilot", status="running", kind="outage", rounds=[], active_run={"run_id": "one"})
        save_json(self.folder / "state.json", state)
        save_json(self.folder / "contract.json", {"case": self.settings, "baseline": {}})
        with patch("agent.ui.web.outage_job", return_value={"status": "completed"}):
            self.assertEqual(batch_view("pilot")["state"]["status"], "interrupted")
            self.assertEqual(batches()[0]["status"], "interrupted")
            with candidate_lock(self.folder):
                self.assertEqual(batch_view("pilot")["state"]["status"], "running")
        with patch("agent.ui.web.outage_job", return_value={"status": "running"}):
            self.assertEqual(batch_view("pilot")["state"]["status"], "running")
        self.assertEqual(json.loads((self.folder / "state.json").read_text()), state)

    def test_context_groups_only_like_tasks(self):
        contract = {"candidates": [{"id": "a"}, {"id": "b"}], "baseline_sha256": "original"}
        base = dict(conditions={"start_hour": 0}, method={"index": "SET"}, hashes={"sql": "a"})
        digest = context_digest(contract, base)
        self.assertEqual(digest, context_digest({**contract, "planner": "other", "candidates": [{"id": "b"}, {"id": "a"}]}, base))
        self.assertNotEqual(digest, context_digest(contract, {**base, "conditions": {"start_hour": 12}}))
        self.assertNotEqual(digest, context_digest({**contract, "baseline_sha256": "new"}, base))
        self.assertNotEqual(digest, context_digest(contract, {**base, "method": {"index": "HI"}}))

    def test_incomplete_solver_coverage_cannot_pass(self):
        option = dict(type="roof_insulation", target={"count": 29}, parameter={"value": 0.1})
        row = dict(candidate=option, parameter=option["parameter"], measure_type=option["type"],
                   submitted_input={"osm": {"target_count": 29, "value": 0.1},
                                    "actual_idf": {"target_count": 28, "value": 0.1}})
        with self.assertRaisesRegex(ValueError, "actual_idf"):
            verify_round(row, option, {}, "", {}, [])
