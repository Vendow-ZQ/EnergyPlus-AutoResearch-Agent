import json
import sqlite3
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from agent.energyplus.catalog import ModelError
from agent.energyplus.scenario_runs import ANNUAL_TIMESTEP_MEASURE, MEASURE, adapter_digest, configure_scenario
from agent.metrics.annual import annual_metrics
from agent.metrics.resilience import main_metrics
from agent.tools.registry import execute_tool
from agent.workspace import fingerprint, tree_digest


class RetrofitExperimentToolTest(unittest.TestCase):
    def test_hourly_adapter_is_used_only_for_annual_scenarios(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        base_digest = tree_digest(MEASURE)
        annual_digest = adapter_digest(MEASURE.parent, 24, ANNUAL_TIMESTEP_MEASURE)
        self.assertNotEqual(base_digest, annual_digest)
        annual = {"scenario": "annual", "zones": ["DORM"], "annual_calendar_year": 2001,
                  "annual_timesteps_per_hour": 1, "adapter_sha256": annual_digest}
        outage = {"scenario": "outage", "zones": ["DORM"], "outage_date": "2026-08-09",
                  "start_hour": 0, "adapter_sha256": base_digest}

        for spec in (annual, outage):
            scenario = spec["scenario"]
            with self.subTest(scenario=scenario):
                folder = root / scenario
                folder.mkdir()
                workflow = folder / "run.osw"
                workflow.write_text('{"steps":[]}')
                configure_scenario(workflow, folder, spec)
                steps = json.loads(workflow.read_text())["steps"]
                self.assertEqual(steps[0]["measure_dir_name"], MEASURE.name)
                if scenario == "annual":
                    self.assertEqual(steps[1:], [{"measure_dir_name": ANNUAL_TIMESTEP_MEASURE.name,
                                                 "arguments": {"timesteps_per_hour": 1}}])
                else:
                    self.assertEqual(len(steps), 1)

    def test_build_is_idempotent_and_rejects_incorrect_readback_without_publishing(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", root))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", root / "models"))
        entry = root / "models/building/v1/design.epJSON"
        entry.parent.mkdir(parents=True)
        original = '{"Material":{"Insulation":{"thickness":0.1}}}'
        entry.write_text(original)
        identity = {"model_id": "building", "revision": "v1", "plan_id": "insulation"}

        def call(tool, **values):
            return execute_tool(tool, json.dumps(values))

        self.assertEqual(call("record_retrofit_plan", **identity, action="save", plan={
            "objective": "Reduce solar heat penetration",
            "measures": [{"title": "Insulate", "target": "Insulation", "change": "Thickness 0.2 m",
                          "rationale": "Reduce heat conduction", "verification": "Compare like-for-like",
                          "evidence": [{"view": "source", "object_id": "Material/Insulation",
                                        "observation": "Thickness 0.1 m"}]}],
        })["status"], "saved")
        edit = {"expected_sha256": fingerprint(entry), "edits": [{"old_text": "0.1", "new_text": "0.2"}],
                "checks": [{"view": "source", "object_id": "Material/Insulation", "field": "thickness",
                            "expected_json": "0.2"}]}
        bad = deepcopy(edit)
        bad["checks"][0]["expected_json"] = "0.3"
        rejected = call("build_experiment_model", **identity, candidate_id="bad", measure_numbers=[1], source_edit=bad)
        self.assertIn("Read-back mismatch", rejected["error"])
        self.assertFalse((root / "workbench/bad").exists())
        args = {**identity, "measure_numbers": [1], "source_edit": edit}
        created = call("build_experiment_model", **args)
        self.assertEqual(created["status"], "verified")
        self.assertEqual(created["verification"]["level"], "source_readback")
        repeated = call("build_experiment_model", **args)
        self.assertEqual(repeated["candidate_id"], created["candidate_id"])
        self.assertEqual(repeated["status"], "already_verified")
        self.assertEqual(entry.read_text(), original)

    def test_outage_metrics_cover_exposure_crossing_and_recovery(self):
        t0 = datetime(2026, 8, 4)
        t1, t2 = t0 + timedelta(hours=24), t0 + timedelta(hours=96)
        step = timedelta(minutes=10)
        timeline = np.array([t0 - step + i * step for i in range(1 + 96 * 6)], dtype=object)
        points = np.full(len(timeline), 29.0)
        points[7:19] = 32
        points[145:151] = 31
        scores = main_metrics(timeline, points, 30, t0, t1, t2, 60)
        self.assertEqual([scores[key] for key in ("degree_hours_c_h", "time_to_first_exceedance_h",
                                                  "exceedance_duration_h", "recovery_time_h", "peak_index_c")],
                         [4, 1, 2, 1, 32])
        points[145:] = 31
        self.assertIsNone(main_metrics(timeline, points, 30, t0, t1, t2, 60)["recovery_time_h"])

    def test_annual_metrics_use_coincident_peaks_and_reject_incomplete_years(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex, Name, KeyValue, Units, ReportingFrequency, ScheduleName);
            CREATE TABLE Time(TimeIndex, Year, Month, Day, Hour, Minute, Interval, EnvironmentPeriodIndex, WarmupFlag);
            CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex, EnvironmentType);
            CREATE TABLE ReportData(TimeIndex, ReportDataDictionaryIndex, Value);
            CREATE TABLE TabularDataWithStrings(ReportName, ReportForString, TableName, RowName, ColumnName, Units, Value);
            INSERT INTO EnvironmentPeriods VALUES (1, 3);
        """)
        start = datetime(2025, 1, 1)
        times = [start + timedelta(hours=i) for i in range(8760)]
        db.executemany("INSERT INTO Time VALUES (?, ?, ?, ?, ?, 0, 60, 1, 0)",
                       ((j, t.year, t.month, t.day, t.hour + 1) for j, t in enumerate(times)))
        names = [("Electricity:Facility", "", "J"), ("Electricity:HVAC", "", "J"),
                 ("Sensible", "A", "J"), ("Sensible", "B", "J"), ("Latent", "A", "J"), ("Latent", "B", "J"),
                 ("Zone Mean Air Temperature", "A", "C"), ("Zone People Occupant Count", "A", "")]
        for idx, (name, key, unit) in enumerate(names, 1):
            frequency = "Zone Timestep" if idx in {7, 8} else "Hourly"
            db.execute("INSERT INTO ReportDataDictionary VALUES (?, ?, ?, ?, ?, NULL)", (idx, name, key, unit, frequency))
            if idx < 7:
                values = ([2] * 8760, [1] * 8760, [4] + [0] * 8759, [0, 5] + [0] * 8758,
                          [1] + [0] * 8759, [0] * 8760)[idx-1]
                values = [value * 3_600_000 for value in values]
            else:
                values = [31] * 8760 if idx == 7 else [1] * 8760
            db.executemany("INSERT INTO ReportData VALUES (?, ?, ?)", ((i, idx, value) for i, value in enumerate(values)))
        for row, value in (("Net Conditioned Building Area", "30.0"), ("Total Building Area", "100.0")):
            db.execute("INSERT INTO TabularDataWithStrings VALUES "
                       "('AnnualBuildingUtilityPerformanceSummary','Entire Facility','Building Area',?,'Area','m2',?)",
                       (row, value))
        method = {"sensible_output": "Sensible", "latent_output": "Latent", "cooling_scope": "Both simulated loads",
                  "cooling_sources": [{"key": key, "weight": 1} for key in ("A", "B")],
                  "threshold_c": 28, "threshold_basis": "Fixture", "bedroom_zones": ["A"]}
        result = annual_metrics(db, ["A"], method)
        self.assertEqual(result["cooling_demand"]["total_kwh_th"], 10)
        self.assertEqual(result["peak_cooling_load"]["thermal_kw"], 5)
        self.assertEqual(result["facility_electricity"]["intensity"]["kwh_el_per_m2"], 175.2)
        self.assertEqual(result["hvac_electricity"]["kwh_el"], 8760)
        self.assertEqual(result["occupied_overheat"]["zones"]["A"]["nighttime_overheated_occupied_hours"], 365 * 9)
        db.execute("DELETE FROM ReportData WHERE TimeIndex=8759 AND ReportDataDictionaryIndex=1")
        with self.assertRaisesRegex(ModelError, "complete January"):
            annual_metrics(db, ["A"], method)
