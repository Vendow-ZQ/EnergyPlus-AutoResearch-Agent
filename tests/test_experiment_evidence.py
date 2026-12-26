import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.energyplus.inspection import read_input
from agent.tools.registry import execute_tool
from agent.workspace import display_path, fingerprint


class ExperimentEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.workspace))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", self.workspace / "models"))
        self.enterContext(patch("agent.metrics.experiment_results.read_input",
                                return_value={"version": "25.2", "objects": []}))
        self.ref = {"candidate_id": "trial", "run_id": "test"}
        self.model = {"model_id": "dorm", "revision": "v1"}

    @staticmethod
    def call(tool, **values):
        return execute_tool(tool, json.dumps(values))

    @staticmethod
    def write(path, record):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")

    def artifacts(self, folder, temperature):
        output = folder / "simulation"
        output.mkdir(parents=True)
        idf = output / "in.idf"
        idf.write_text("Version,25.2;", encoding="utf-8")
        sql = output / "eplusout.sql"
        db = sqlite3.connect(sql)
        with db:
            db.executescript("""
                CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex, Name, KeyValue, Units,
                    ReportingFrequency, IsMeter, ScheduleName);
                CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex, EnvironmentName, EnvironmentType);
                CREATE TABLE Time(TimeIndex, EnvironmentPeriodIndex, SimulationDays, Year, Month, Day,
                    Hour, Minute, Dst, Interval, WarmupFlag, IntervalType);
                CREATE TABLE ReportData(TimeIndex, ReportDataDictionaryIndex, Value);
                INSERT INTO ReportDataDictionary VALUES
                    (1, 'Zone Mean Air Temperature', 'DORM', 'C', 'Zone Timestep', 0, '');
                INSERT INTO EnvironmentPeriods VALUES (1, 'summer', 3);
                INSERT INTO Time VALUES (1,1,1,2026,8,9,1,0,0,60,0,-1);
            """)
            db.execute("INSERT INTO ReportData VALUES (1,1,?)", (temperature,))
        db.close()
        result = {"status": "completed", "files": {file.name: display_path(file) for file in (sql, idf)},
                  "result": display_path(folder / "result.json")}
        self.write(folder / "result.json", result)
        return result, fingerprint(idf)

    def pair(self):
        folder = self.workspace / "workbench/trial/experiments/test"
        baseline, baseline_sha = self.artifacts(folder / "baseline", 32)
        candidate, candidate_sha = self.artifacts(folder / "candidate", 30)
        self.write(folder / "experiment.json", {"zone": "DORM", "threshold_c": 28, "model": {"baseline": self.model}})
        self.write(folder / "result.json", {
            "status": "completed", "cases": {"baseline": baseline, "candidate": candidate},
            "solver_inputs": {"baseline": {"sha256": baseline_sha}, "candidate": {"sha256": candidate_sha}},
        })

    def test_source_selection_and_completed_results_use_one_reader(self):
        self.pair()
        folder = self.workspace / "workbench/trial/runs/test"
        self.artifacts(folder, 33)
        self.assertIn("ambiguous", self.call("read_experiment_evidence", **self.ref, view="run")["error"])
        row = self.call("read_experiment_evidence", **self.ref, source="openstudio", view="outputs")
        self.assertEqual(row["outputs"][0]["key"], "DORM")
        self.assertEqual(row["run"]["source"], "openstudio")
        row = self.call("compute_experiment_metrics", **self.ref, source="openstudio", action="compute",
                        temperature={"zone": "DORM"})
        self.assertEqual(row["metrics"]["peak_air_temperature_c"], 33)
        rejected = self.call("compute_experiment_metrics", **self.ref, source="openstudio", action="compute",
                             metric_profile="resilience")
        self.assertIn("audited outage", rejected["error"])
        pair = self.call("read_experiment_evidence", **self.ref, source="paired", view="run")
        self.assertEqual(set(pair["result"]["cases"]), {"baseline", "candidate"})
        self.assertIn("Specify case", self.call("read_experiment_evidence", **self.ref, source="paired", view="outputs")["error"])

    def test_paired_metrics_and_evaluation_are_reusable_as_next_plan_evidence(self):
        self.pair()
        refs = {case: {**self.ref, "case": case} for case in ("baseline", "candidate")}
        for ref in refs.values():
            result = self.call("compute_experiment_metrics", **ref, action="compute")
            self.assertEqual(result["metric_profile"], "temperature")
        evaluation = self.call("evaluate_retrofit", **refs)
        self.assertEqual(evaluation["metrics"]["peak_air_temperature_c"]["delta"], -2)
        again = self.call("evaluate_retrofit", **refs)
        self.assertEqual(again["status"], "already_evaluated")
        saved = self.call("read_experiment_evidence", **refs["candidate"], view="evaluation",
                          evaluation_id=evaluation["evaluation_id"])
        self.assertEqual(saved["record"]["conclusion"], "observed_improvement")

        model = self.workspace / "models/dorm/v1/design.epJSON"
        self.write(model, {"Zone": {"DORM": {}}})
        obj = read_input(model)["objects"][0]
        plan = {"objective": "Confirm heat reduction", "hypothesis": {
            "statement": "A second proposed change will reduce the air-temperature peak.",
            "primary_metric": "peak air temperature in DORM, deg C", "acceptance_criterion": "Lower peak under the same weather",
        }, "experiment_evidence": {"previous_evaluation": saved["evaluation_record"]},
            "measures": [{"title": "Next candidate", "target": "DORM", "change": "Test a second value",
                          "rationale": "Assess the direction near the earlier result", "verification": "Same comparison",
                          "evidence": [{"view": "source", "object_id": obj["id"], "observation": "Zone exists"}]}]}
        ids = {**self.model, "plan_id": "next"}
        receipt = self.call("record_retrofit_plan", **ids, action="save", plan=plan)
        self.assertEqual(receipt["status"], "saved")
        stored = self.call("record_retrofit_plan", **ids, action="get")["record"]
        self.assertEqual(stored["experiment_evidence"]["baseline_metrics"], saved["record"]["baseline_metrics"])

    def test_background_evaluation_can_be_queued_before_the_outage_audit_exists(self):
        roots = (self.workspace / "workbench/trial/experiments/baseline", self.workspace / "workbench/trial/experiments/candidate")
        for folder, case in zip(roots, ("baseline", "candidate"), strict=True):
            self.write(folder / "result.json", {"status": "running"})
            self.write(folder / "experiment.json", {"kind": "scenario", "scenario": "outage", "case": case,
                       "zones": ["DORM"], "baseline_sha256": "same", "model": {"baseline": self.model,
                                                                            "plan": {"plan_id": "test"}}})
        refs = {case: {"candidate_id": "trial", "run_id": case} for case in ("baseline", "candidate")}
        with (patch("agent.research.evaluation_jobs.resolve_openstudio", return_value=Path("/mock/openstudio")),
              patch("agent.research.evaluation_jobs.launch_worker") as launch,
              patch("agent.research.evaluation_jobs.wait_for_worker", return_value={"status": "queued"})):
            self.assertEqual(self.call("evaluate_retrofit", **refs, action="when_ready", resilience_index="SET")["status"],
                             "queued")
        self.assertEqual(launch.call_args.args[2], "agent.research.evaluation_worker")
