import json
import os
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import Mock, patch

from agent.energyplus.simulation import RunCancelled, launch_openstudio
from agent.energyplus.run_results import SimulationResult, outage_window
from agent.llm.stream import ModelTurn
from agent.metrics.resilience import score_resilience
from agent.research.activity import activity_after, log_event
from agent.research.baselines import baseline_matches
from agent.research.outage_curve import batch_outage_curve
from agent.research.outage_study import OutageDriver, OutageSettings, configure_planner, extend_batch, remaining_strategies, replay_round, stop_batch
from agent.research.store import save_json
from agent.research.study_scores import SCORE_METHOD, annual_rows, resilience_score
from agent.ui.web import WorkbenchHandler, batch_view, batches, delete_batch
from agent.workspace import candidate_lock


class WebWorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.settings = {"title": "test", "model_id": "dorm", "revision": "v1", "weather_id": "weather", "window": "w",
                         "outage_date": "2026-08-09", "max_rounds": 4, "metrics": ["SET.degree_hours_c_h"],
                         "primary_metric": "SET.degree_hours_c_h"}

    def test_timestamp_title_stays_plain_and_keeps_custom_labels(self):
        folder = self.root / ".studies" / "outage-example"
        folder.mkdir(parents=True)
        state = dict(study_id=folder.name, title="20261209011437", kind="outage", status="completed", rounds=[])
        save_json(folder / "state.json", state)
        save_json(folder / "contract.json", {"baseline": {}, "case": dict(self.settings, model_id="taoyuan_11a_b_l0",
                  zones=["TZ_F05_B518"], start_hour="00", resilience_index="SET")})
        self.assertEqual(batches()[0]["title"], state["title"])
        self.assertEqual(batch_view(folder.name)["state"]["title"], state["title"])
        self.assertEqual(json.loads((folder / "state.json").read_text()), state)
        save_json(folder / "state.json", dict(state, title="自定义"))
        self.assertEqual(batches()[0]["title"], "自定义")

    def test_deleted_batch_files_are_removed_permanently(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        state = {"kind": "outage", "status": "completed", "study_id": "trial", "rounds": []}
        save_json(folder / "state.json", state)
        log_event(folder, "status", "批次已完成")
        (folder / "baseline").mkdir()
        (folder / "baseline" / "model.idf").write_text("snapshot")
        other = self.root / "workbench" / "shared.idf"
        other.parent.mkdir()
        other.write_text("shared simulation evidence")

        handler = Mock(path="/api/batches/trial/delete")
        handler.headers.get_content_type.return_value = "application/json"
        handler.allowed_host.return_value = True
        for body, expected in [(b"{}", 400), (b'{"confirm":"another"}', 400), (b'{"confirm":"trial"}', 200)]:
            handler.headers.get.side_effect = {"Content-Length": str(len(body))}.get
            handler.rfile = BytesIO(body)
            WorkbenchHandler.do_POST(handler)
            self.assertEqual(handler.reply.call_args.args[0], expected)
            self.assertEqual(folder.exists(), expected != 200)

        self.assertFalse(folder.exists())
        self.assertEqual(batches(include_deleted=True), [])
        self.assertTrue(other.is_file())
        with self.assertRaises(FileNotFoundError):
            batch_view("trial")
        with self.assertRaises(FileNotFoundError):
            extend_batch("trial", 1)

    def test_purge_can_retry_for_a_previously_archived_batch(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        save_json(folder / "state.json", {"kind": "outage", "status": "completed", "study_id": "trial", "rounds": []})
        (folder / ".deleted").touch()
        with patch("agent.ui.web.rmtree", side_effect=PermissionError("temporary")), self.assertRaises(PermissionError):
            delete_batch("trial")
        self.assertFalse(folder.exists())
        delete_batch("trial")
        self.assertFalse((folder.parent / ".purging-trial").exists())

    def test_batch_with_active_driver_or_detached_job_cannot_be_deleted(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        save_json(folder / "state.json", {"kind": "outage", "status": "running", "study_id": "trial",
                                          "active_run": {"candidate_id": "candidate", "run_id": "outage"}, "rounds": []})
        with candidate_lock(folder), self.assertRaises(BlockingIOError):
            delete_batch("trial")
        with patch("agent.ui.web.run_scenario", return_value={"status": "running"}), self.assertRaises(BlockingIOError):
            delete_batch("trial")
        self.assertTrue((folder / "state.json").is_file())

    def test_selected_optimization_metric_must_be_in_the_study(self):
        self.assertEqual(OutageSettings.model_validate(self.settings).max_rounds, 4)
        with self.assertRaisesRegex(ValueError, "主优化指标"):
            OutageSettings.model_validate({**self.settings, "primary_metric": "HI.recovery_time_h"})

    def test_initial_report_reads_baseline_and_annual_evidence_before_any_round(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        evidence = self.root / "workbench" / "dorm" / "runs" / "annual" / "metrics" / "energy.json"
        evidence.parent.mkdir(parents=True)
        save_json(evidence, {"metrics_id": "energy", "metrics": {
            "cooling_demand": {}, "peak_cooling_load": {}, "hvac_electricity": {},
            "facility_electricity": {"kwh_el": 1500}, "occupied_overheat": {},
        }})
        save_json(folder / "state.json", {"kind": "outage", "status": "ready", "study_id": "trial", "rounds": [],
                  "baseline": {"score": {"score": 75, "zones": {"DORM": {
                      "burden": 1 / 3, "components": {"degree_hours_c_h": 1},
                  }}}},
                  "annual_baseline": {"metrics_record": evidence.relative_to(self.root).as_posix()}})
        save_json(folder / "contract.json", {"baseline": {}, "case": {
            "zones": ["DORM"], "resilience_index": "SET", "annual": {"groups": ["facility_electricity"]},
        }})
        report = batch_view("trial")["initial_report"]
        self.assertIn("75.00 分", report["analysis"])
        self.assertIn("DORM", report["analysis"])
        self.assertEqual(report["annual"][0]["baseline"], 1500)

    def test_outage_curve_aligns_the_selected_round_and_plots_requested_windows(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        base_ref = {"candidate_id": "base", "run_id": "baseline"}
        round_ref = {"candidate_id": "candidate", "run_id": "outage"}
        save_json(folder / "state.json", {"kind": "outage", "baseline": {"run": base_ref},
                                         "rounds": [{"round": 1, "run": round_ref}]})
        base_sql = folder / "baseline.sql"
        candidate_sql = folder / "candidate.sql"
        base_sql.touch()
        candidate_sql.touch()
        base = Mock(zones=["A","B"], comparison_settings={"weather_sha256": "weather"})
        base.artifact_paths.return_value = (base_sql, None)
        candidate = Mock(job_status="completed", comparison_settings=base.comparison_settings)
        candidate.artifact_paths.return_value = (candidate_sql, None)
        start = datetime(2026, 8, 9, 12)
        for duration in (24, 48, 168):
            with self.subTest(duration=duration):
                restore = start + timedelta(hours=duration)
                end = restore + timedelta(hours=min(duration,72))
                base.outage_window.return_value = candidate.outage_window.return_value = (start, restore, restore + timedelta(hours=72))
                with (
                    patch("agent.research.outage_curve.load_simulation_result", side_effect=[base,candidate]),
                    patch("agent.research.outage_curve.comparison_runs", return_value=(base,candidate)),
                    patch("agent.research.outage_curve.read_curve", side_effect=[(31.2,),(30.4,)]) as read,
                ):
                    curve = batch_outage_curve("trial",1,"B","SET")
                self.assertEqual((curve["start_hour"],curve["restore_hour"],curve["end_hour"]),
                                 (-duration,duration,duration+min(duration,72)))
                self.assertEqual((curve["baseline"],curve["candidate"],curve["round"]), ((31.2,),(30.4,),1))
                self.assertEqual(curve["threshold_c"], 30)
                self.assertEqual(read.call_args.args[2:], (("B",),start-timedelta(hours=duration),end,"SET"))

    def test_selected_index_must_match_the_metrics(self):
        self.assertEqual(OutageSettings.model_validate({**self.settings, "resilience_index": "SET"}).resilience_index, "SET")
        with self.assertRaisesRegex(ValueError, "所选的 HI 或 SET"):
            OutageSettings.model_validate({**self.settings, "resilience_index": "HI"})

    def test_new_batch_accepts_only_set_without_changing_legacy_contracts(self):
        from agent.research.outage_study import create_batch

        payload = {key: value for key, value in self.settings.items() if key not in {"window", "primary_metric"}}
        payload.update(zones=["DORM"], resilience_index="HI")
        self.assertEqual(OutageSettings.model_validate(payload).resilience_index, "HI")
        with self.assertRaisesRegex(ValueError, "新建断电批次统一使用 SET"):
            create_batch(payload)

    def test_create_form_options_advertise_the_backend_search_goals(self):
        handler = Mock(path="/api/options")
        with (patch("agent.ui.web.inventory", return_value=([], {})),
              patch("agent.ui.web.list_chat_models", return_value=[])):
            WorkbenchHandler.do_GET(handler)
        status, options = handler.reply.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(options["search_goals"], ("improve", "characterize"))
        for goal in options["search_goals"]:
            self.assertEqual(OutageSettings.model_validate({**self.settings, "search_goal":goal}).search_goal, goal)

    def test_workbench_offers_only_r7_and_r4_with_their_registered_weather(self):
        handler = Mock(path="/api/options")
        r7 = "taoyuan_11a_b_l0/taoyuan_20261227_r7"
        r4 = "liyuan_2_tower/liyuan_20261227_r4"
        models = [dict(id=key, weather_id=key+"/inputs/weather.epw")
                  for key in (r4, "taoyuan_11a_b_l0/taoyuan_20261227_r6", r7, "liyuan_2_tower/liyuan_20261227")]
        weather = {m["weather_id"]: (None, {"id": m["weather_id"]}) for m in models}
        with (patch("agent.ui.web.inventory", return_value=(models, weather)),
              patch("agent.ui.web.annual_inventory", return_value={}),
              patch("agent.ui.web.list_chat_models", return_value=[])):
            WorkbenchHandler.do_GET(handler)
        status, choices = handler.reply.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in choices["models"]], [r7, r4])
        self.assertEqual([w["id"] for w in choices["weather"]], [r7+"/inputs/weather.epw", r4+"/inputs/weather.epw"])

    def test_multi_zone_batch_includes_all_five_metrics_and_validates_annual_scope(self):
        payload = {key: value for key, value in self.settings.items() if key not in {"window", "primary_metric"}}
        payload.pop("resilience_index", None)
        payload.update(zones=["DORM1", "DORM2"])
        settings = OutageSettings.model_validate(payload)
        self.assertEqual(len(settings.metrics), 5)
        self.assertEqual(settings.resilience_index, "SET")
        self.assertTrue(all(key.startswith("SET.") for key in settings.metrics))
        with self.assertRaisesRegex(ValueError, "过热需要填写"):
            OutageSettings.model_validate({**payload, "annual": {"weather_id": "annual", "groups": ["occupied_overheat"]}})
        with self.assertRaisesRegex(ValueError, "卧室夜间评价热区"):
            OutageSettings.model_validate({**payload, "annual": {"weather_id": "annual", "groups": ["occupied_overheat"],
                                          "threshold_c": 30, "threshold_basis": "Study protocol", "bedroom_zones": ["DORM3"]}})

    def test_report_metric_selection_preserves_score_inputs(self):
        payload = {key: value for key, value in self.settings.items() if key not in {"window", "primary_metric"}}
        payload.update(zones=["DORM1"], resilience_index="HI")
        for selected in ([], ["peak_index_c"], ["resilience_score", "degree_hours_c_h"]):
            settings = OutageSettings.model_validate({**payload, "report_metrics": selected})
            saved = OutageSettings.model_validate(settings.model_dump(mode="json"))
            self.assertEqual(saved.report_metrics, selected)
            self.assertEqual(len(saved.metrics), 5)
        self.assertIsNone(OutageSettings.model_validate(payload).report_metrics)
        for invalid in (["peak_index_c", "peak_index_c"], ["HI.peak_index_c"]):
            with self.assertRaises(ValueError):
                OutageSettings.model_validate({**payload, "report_metrics": invalid})

    def test_score_uses_equal_normalized_burdens_and_keeps_censor_flags(self):
        cool = {"degree_hours_c_h": 0, "exceedance_duration_h": 0, "peak_index_c": 30,
                "time_to_first_exceedance_h": None, "first_exceedance_status": "not_exceeded_during_24h", "recovery_time_h": 0}
        hot = {"degree_hours_c_h": 240, "exceedance_duration_h": 24, "peak_index_c": 42.2,
               "time_to_first_exceedance_h": 0, "recovery_time_h": None, "recovery_status": "not_recovered_in_72h"}
        score = resilience_score({"DORM1": {"HI": cool}, "DORM2": {"HI": hot}}, "HI")
        self.assertAlmostEqual(score["zones"]["DORM1"]["score"], 100)
        self.assertAlmostEqual(score["zones"]["DORM2"]["score"], 50)
        self.assertAlmostEqual(score["score"], 100 / 1.5)
        self.assertEqual(score["zones"]["DORM2"]["censored"], ["recovery_time_h"])

    def test_multi_day_window_uses_requested_duration_and_scales_censor_bound(self):
        t0, t1, t2 = outage_window({"outage_date": "2026-08-09", "start_hour": 12, "outage_hours": 168})
        self.assertEqual((t0.hour, t1 - t0, t2 - t1), (12, timedelta(days=7), timedelta(days=3)))
        row = {"degree_hours_c_h": 0, "exceedance_duration_h": 0, "peak_index_c": 30,
               "time_to_first_exceedance_h": None, "first_exceedance_status": "not_exceeded_during_event", "recovery_time_h": 0}
        method = {**SCORE_METHOD, "event_hours": 168, "degree_hours_scale_c_h": 1680}
        self.assertEqual(resilience_score({"DORM": {"HI": row}}, "HI", method)["score"], 100)

    def test_annual_missing_measurement_is_not_shown_as_zero_or_a_zone(self):
        missing = {"status": "unavailable", "reason": "No hourly cooling output"}
        report = annual_rows({"metrics": {"occupied_overheat": {"overheated_occupied_hours": missing}}},
                             {"occupied_overheat": missing}, ["occupied_overheat"], [])
        self.assertTrue(all(row["zone"] is None and row["status"] == "unavailable" for row in report))
        self.assertEqual(report[0]["context"], missing["reason"])

    def test_extend_only_counts_completed_rounds_and_reuses_existing_evidence(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        (folder / ".stop").touch()
        state = {"kind": "outage", "study_id": "trial", "status": "cancelled", "max_rounds": 4,
                 "baseline": {"run_id": "old", "metrics_record": "finished-baseline"},
                 "annual_baseline": {"run_id": "stopped"},
                 "rounds": [{"round": 1, "phase": "completed"}, {"round": 2, "phase": "simulating"}]}
        save_json(folder / "state.json", state)
        save_json(folder / "contract.json", {"variants": [0.25, 0.35, 0.45]})
        extend_batch("trial", 2)
        result = json.loads((folder / "state.json").read_text())
        self.assertEqual((result["status"], result["max_rounds"]), ("ready", 3))
        self.assertEqual(result["rounds"][-1]["phase"], "cancelled")
        self.assertEqual(result["baseline"], state["baseline"])
        self.assertNotEqual(result["annual_baseline"]["run_id"], "stopped")
        self.assertEqual(result["interrupted_baselines"], [state["annual_baseline"]])
        self.assertFalse((folder / ".stop").exists())
        with self.assertRaises(BlockingIOError):
            extend_batch("trial", 2)

    def test_hi_only_scoring_uses_air_temperature_and_humidity(self):
        t0 = datetime(2026, 8, 9)
        t1, t2 = t0 + timedelta(days=1), t0 + timedelta(days=4)
        times = [t0 - timedelta(days=1) + timedelta(minutes=10 * i) for i in range(720)]
        records = {"Zone Mean Air Temperature": [31.0] * len(times),
                   "Zone Air Relative Humidity": [60.0] * len(times)}

        def read(_connection, requests, **_query):
            return {request: (times, records[request[0]], 10) for request in requests}

        with patch("agent.metrics.resilience.output_series_many", side_effect=read):
            result = score_resilience(None, ["DORM"], t0, t1, t2, "outage", index="HI")
        self.assertEqual(set(result["zones"]["DORM"]), {"HI"})
        self.assertEqual(set(result["thresholds_c"]), {"HI"})
        self.assertGreater(result["zones"]["DORM"]["HI"]["degree_hours_c_h"], 0)

    def test_reference_plan_uses_evidence_and_does_not_repeat_variants(self):
        driver = OutageDriver.__new__(OutageDriver)
        driver.settings = OutageSettings.model_validate(self.settings)
        driver.folder = self.root
        driver.frozen = {"planner": {"policy": "reference"}, "variants": [0.25, 0.35, 0.45, 0.55]}
        driver.state = {"study_id": "trial", "rounds": [
            {"round": 1, "shgc": 0.35, "metrics": [{"id": self.settings["primary_metric"], "status": "improved"}],
             "assessment": "超限度时降低"},
            {"round": 2, "shgc": 0.25, "metrics": [{"id": self.settings["primary_metric"], "status": "worsened"}],
             "assessment": "超限度时增加"},
        ]}
        planned = driver.plan()
        self.assertEqual((planned["shgc"], planned["based_on"], planned["candidate_id"]), (0.55, [1, 2], "trial-r3"))
        self.assertEqual(json.loads(next(activity_after(self.root, 0))[1])["kind"], "thinking")

    def test_model_planner_receives_baseline_run_metrics_and_previous_evaluation(self):
        driver = OutageDriver.__new__(OutageDriver)
        driver.settings = OutageSettings.model_validate(self.settings)
        driver.frozen = {"planner": {"policy": "model"}, "variants": [0.25, 0.35],
                         "baseline": {"model_id": "dorm", "revision": "v1"},
                         "glazing": {"shgc": 0.65}, "target": {"zone": "DORM"}}
        ref = {"candidate_id": "base", "run_id": "outage"}
        folder = self.root / "workbench/base/experiments/outage"
        folder.mkdir(parents=True)
        save_json(folder / "experiment.json", {"kind": "scenario", "case": "baseline", "scenario": "outage",
                                                "outage_date": "2026-08-09", "start_hour": 0})
        save_json(folder / "result.json", {"status": "completed", "audit": {"grid_schedule_verified": True}})
        driver.state = {"study_id": "trial",
                        "baseline": {"run": ref, "metrics_record": "baseline.json", "metrics": {"HI": 45}},
                        "rounds": [{"round": 1, "shgc": 0.35, "metrics": [], "assessment": "First result",
                                    "evaluation": "round1.json"}]}
        with patch.object(driver, "ask", return_value='{"shgc":0.25,"reason":"Test a lower SHGC"}') as ask:
            planned = driver.plan()
        evidence = ask.call_args.args[2]
        self.assertEqual(evidence["baseline_model"]["revision"], "v1")
        self.assertTrue(evidence["baseline_run"]["audit"]["grid_schedule_verified"])
        self.assertEqual(evidence["baseline_metrics"]["record"], "baseline.json")
        self.assertEqual(evidence["history"][0]["evaluation"], "round1.json")
        self.assertEqual(planned["shgc"], 0.25)

    def test_events_are_separate_and_stop_targets_one_batch(self):
        a, b = (self.root / ".studies" / item for item in ("a", "b"))
        for folder in (a, b):
            folder.mkdir(parents=True)
            save_json(folder / "state.json", {"kind": "outage", "status": "running"})
            log_event(folder, "plan", folder.name)
        self.assertTrue(stop_batch("a"))
        self.assertTrue((a / ".stop").is_file())
        self.assertFalse((b / ".stop").exists())
        self.assertEqual([json.loads(data)["title"] for _, data in activity_after(b, 0)], ["b"])

    def test_sse_reconnect_resumes_at_the_complete_byte_offset(self):
        save_json(self.root / "state.json", {})
        log_event(self.root, "reasoning", "推理", "很长的流式推理" * 600)
        cursor, first = next(activity_after(self.root, 0))
        self.assertEqual(json.loads(first)["text"], "很长的流式推理" * 600)
        body = '{"kind":"answer_delta","title":"模型","text":"结果"}'.encode()
        with (self.root / "events.jsonl").open("ab") as journal:
            journal.write(body)
            journal.flush()
            self.assertEqual(list(activity_after(self.root, cursor)), [])
            journal.write(b"\n")
        sent = []

        def write(chunk):
            sent.append(chunk)
            if chunk.startswith(b"id: "):
                raise BrokenPipeError

        handler = Mock(headers={"Last-Event-ID": str(cursor)})
        handler.wfile.write.side_effect = write
        WorkbenchHandler.stream_activity(handler, self.root)
        handler.send_header.assert_any_call("Content-Type", "text/event-stream; charset=utf-8")
        self.assertEqual(sent[1], f"id: {cursor + len(body) + 1}\nevent: activity\ndata: ".encode() + body + b"\n\n")

    def test_round_stream_keeps_model_output_and_complete_tool_exchange(self):
        driver = OutageDriver.__new__(OutageDriver)
        driver.folder = self.root
        driver.cancel_file = self.root / ".stop"
        driver.frozen = {"planner": {"profile": "test", "model": "model"}}
        driver.state = {"phase": "planning", "rounds": [{"round": 1}]}
        chunks = [{"kind": "reasoning", "text": "原因"}, {"kind": "summary", "text": "摘要"},
                  {"kind": "answer_delta", "text": "可检验假设"}]

        def stream(_messages, emit, *, tools, check_cancel):
            for chunk in chunks:
                emit(chunk)
            return ModelTurn("可检验假设", [], [])

        with patch("agent.research.outage_study.open_model") as model:
            model.return_value.__enter__.return_value.stream.side_effect = stream
            self.assertEqual(driver.ask("实验设计", "instructions", {}), "可检验假设")
        driver.tool("read", lambda values: {"status": "completed", "values": values}, {"test": "输入"})
        entries = [json.loads(data) for _, data in activity_after(self.root, 0)]
        self.assertEqual([entry["kind"] for entry in entries],
                         ["thinking", "reasoning", "summary", "answer_delta", "thinking", "tool", "tool"])
        self.assertTrue(all(entry["round"] == 2 for entry in entries))
        self.assertEqual(entries[-1]["call_id"], entries[-2]["call_id"])
        self.assertEqual(entries[-1]["payload"]["values"], {"test": "输入"})

    def test_round_replay_keeps_the_original_and_has_new_solver_identity(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        original = {"round": 1, "phase": "completed", "window": "w", "shgc": 0.35, "reason": "hypothesis"}
        state = {"study_id": "trial", "kind": "outage", "status": "completed", "rounds": [original],
                 "next_hypothesis": {"candidate_id": "trial-r2"}}
        save_json(folder / "state.json", state)
        replay_round("trial", 1)
        driver = OutageDriver.__new__(OutageDriver)
        driver.state = json.loads((folder / "state.json").read_text())
        self.assertEqual(driver.state["rounds"], [original])
        self.assertEqual(driver.state["max_rounds"], 2)
        self.assertNotIn("next_hypothesis", driver.state)
        step = driver.next_step()
        self.assertEqual((step["round"], step["replay_of"], step["candidate_id"]), (2, 1, "trial-r2-replay"))
        self.assertEqual((step["window"], step["shgc"]), ("w", 0.35))
        driver.state["rounds"].append({**step, "phase": "completed"})
        self.assertEqual(remaining_strategies({"strategies": [{"window": "w", "shgc": 0.35},
                                                             {"window": "w", "shgc": 0.45}]}, driver.state), 1)

    def test_new_rounds_do_not_start_before_baseline_preparation(self):
        driver = OutageDriver.__new__(OutageDriver)
        driver.frozen = {"baseline_policy": "prepare_first"}
        driver.state = {"status": "ready", "baseline_status": "needed", "rounds": []}
        driver.drive()
        self.assertEqual(driver.state["status"], "ready")

    def test_baseline_reuse_requires_identical_solver_and_event_conditions(self):
        model = Mock()
        model.describe.return_value = {"model_id": "dorm", "revision": "v1"}
        conditions = {"scenario": "outage", "start_hour": 12, "zones": ["DORM_1"],
                      "solver_sha256": "solver-v1"}
        run = Mock(source="scenario", role="baseline", job_status="completed", baseline_sha256="snapshot",
                   baseline=model.describe(), comparison_settings=conditions, audit={"grid_schedule_verified": True})
        self.assertTrue(baseline_matches(run, model, "snapshot", conditions))
        self.assertFalse(baseline_matches(run, model, "snapshot", {**conditions, "start_hour": 0}))
        self.assertFalse(baseline_matches(run, model, "snapshot", {**conditions, "solver_sha256": "solver-v2"}))

    def test_annual_baseline_reuse_rejects_legacy_timestep(self):
        model = Mock()
        legacy = SimulationResult("base", "annual-old", "scenario", self.root, self.root, {}, "completed",
                                  {"scenario": "annual"}, role="baseline", baseline=model.describe(),
                                  baseline_sha256="snapshot", audit={"coverage_hours": 8760})
        hourly = replace(legacy, run_id="annual-hourly", settings={**legacy.settings, "annual_timesteps_per_hour": 1})
        conditions = hourly.comparison_settings
        self.assertEqual(conditions["annual_timesteps_per_hour"], 1)
        self.assertTrue(baseline_matches(hourly, model, "snapshot", conditions))
        self.assertFalse(baseline_matches(legacy, model, "snapshot", conditions))

    def test_changing_planner_preserves_paused_batch_evidence(self):
        folder = self.root / ".studies" / "trial"
        folder.mkdir(parents=True)
        baseline = {"metrics_record": "baseline-metrics"}
        state = {"status": "paused", "kind": "outage", "baseline": baseline, "rounds": [{"round": 1}]}
        save_json(folder / "state.json", state)
        configure_planner("trial", {"policy": "reference"})
        changed = json.loads((folder / "state.json").read_text())
        self.assertEqual(changed["status"], "paused")
        self.assertEqual(changed["planner"], {"policy": "reference"})
        self.assertEqual(changed["baseline"], baseline)
        self.assertEqual(changed["rounds"], state["rounds"])

    def test_stop_marker_terminates_the_running_simulation_process(self):
        marker = self.root / ".stop"
        pid_file = self.root / "pid"
        command = [sys.executable, "-c", "import os, pathlib, sys, time; "
                   "pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)", str(pid_file)]

        def request_stop():
            deadline = monotonic() + 4
            while not pid_file.is_file() and monotonic() < deadline:
                sleep(0.02)
            marker.touch()

        stop = Thread(target=request_stop, daemon=True)
        stop.start()
        with self.assertRaises(RunCancelled):
            launch_openstudio(command, self.root / "workflow.osw", self.root / "run.log", 8, marker)
        stop.join()
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
