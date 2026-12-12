import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.energyplus.catalog import ModelError
from agent.energyplus.experiment import run_experiment_worker
from agent.metrics.zone_temperature import compare_zone_temperature
from agent.tools.registry import execute_tool


class EnergyPlusExperimentTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", self.root / "models"))
        baseline = self.root / "models/building/v1"
        baseline.mkdir(parents=True)
        (baseline / "manifest.json").write_text('{"entry":"model.osw"}')
        (baseline / "model.osw").write_text('{"seed_file":"seed.osm","weather_file":"weather.epw","steps":[]}')
        (baseline / "seed.osm").write_text("original")
        (baseline / "weather.epw").write_text("weather")
        created = execute_tool("create_model_candidate", '{"model_id":"building","candidate_id":"trial"}')
        self.assertEqual(created["status"], "created")
        self.candidate = self.root / created["model_directory"]
        self.folder = self.candidate.parent / "experiments/test"

    def call(self, action="submit", **params):
        return execute_tool("run_energyplus_experiment", json.dumps({
            "action": action, "candidate_id": "trial", "experiment_id": "test", **params,
        }))

    def submit_without_launching(self):
        with (
            patch("agent.energyplus.experiment.resolve_openstudio", return_value=Path("/mock/openstudio")),
            patch("agent.energyplus.experiment.launch_worker") as launch,
            patch("agent.energyplus.experiment.wait_for_worker", side_effect=lambda _worker, _wait, folder:
                  json.loads((folder / "result.json").read_text())),
        ):
            record = self.call()
            self.assertEqual(record["status"], "preparing")
            self.assertEqual(self.call(), record)
            self.assertIn("different settings", self.call(timeout_seconds=20)["error"])
            launch.assert_called_once()
        return record

    def test_submitting_snapshots_both_cases_and_is_idempotent(self):
        (self.candidate / "seed.osm").write_text("before submission")
        self.submit_without_launching()
        (self.candidate / "seed.osm").write_text("after submission")
        self.assertEqual((self.folder / "baseline/inputs/seed.osm").read_text(), "original")
        self.assertEqual((self.folder / "candidate/inputs/seed.osm").read_text(), "before submission")

    def test_experiment_rejects_different_weather_before_running_a_case(self):
        (self.candidate / "weather.epw").write_text("different weather")
        self.submit_without_launching()
        with (
            patch("agent.energyplus.experiment.read_input", return_value={"objects": []}),
            patch("agent.energyplus.experiment.finish_run") as run,
        ):
            run_experiment_worker(self.folder, Path("/mock/openstudio"))
            run.assert_not_called()
        result = self.call(action="status")
        self.assertEqual(result["status"], "failed")
        self.assertIn("weather_sha256", result["error"])
        self.assertEqual(result["cases"]["candidate"]["status"], "not_started")

    def test_temperature_metrics_require_matched_complete_timesteps(self):
        control = self.root / "control.sql"
        candidate = self.root / "candidate.sql"
        self.make_sql(control, (30, 32))
        self.make_sql(candidate, (29, 27))
        result = compare_zone_temperature(control, candidate, "Dorm", 28)
        self.assertEqual(result["intervals"], 2)
        self.assertEqual(result["baseline"]["peak_air_temperature_c"], 32)
        self.assertEqual(result["delta_candidate_minus_baseline"], {
            "peak_air_temperature_c": -3, "mean_air_temperature_c": -3,
            "hours_above_threshold": -0.25, "degree_hours_above_threshold_c_h": -1.25,
        })
        with closing(sqlite3.connect(candidate)) as connection:
            connection.execute("UPDATE Time SET Minute=31 WHERE TimeIndex=2")
            connection.commit()
        with self.assertRaisesRegex(ModelError, "different simulation intervals"):
            compare_zone_temperature(control, candidate, "Dorm", 28)
        with closing(sqlite3.connect(candidate)) as connection:
            connection.execute("DELETE FROM ReportData WHERE TimeIndex=2")
            connection.commit()
        with self.assertRaisesRegex(ModelError, "Incomplete"):
            compare_zone_temperature(control, candidate, "Dorm", 28)

    @staticmethod
    def make_sql(path: Path, values: tuple[int, int]) -> None:
        with closing(sqlite3.connect(path)) as c:
            c.executescript("""
                CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex, EnvironmentName, EnvironmentType);
                CREATE TABLE Time(TimeIndex, EnvironmentPeriodIndex, SimulationDays, Year, Month, Day,
                                  Hour, Minute, Dst, Interval, WarmupFlag, IntervalType);
                CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex, Units, Name, KeyValue,
                                                  ReportingFrequency, ScheduleName);
                CREATE TABLE ReportData(TimeIndex, ReportDataDictionaryIndex, Value);
                INSERT INTO EnvironmentPeriods VALUES (1, 'SUMMER', 3);
                INSERT INTO Time VALUES (1, 1, 1, 2026, 7, 2, 1, 15, 0, 15, 0, -1),
                                        (2, 1, 1, 2026, 7, 2, 1, 30, 0, 15, 0, -1),
                                        (3, 1, 1, 2026, 7, 2, 1, 45, 0, 15, 1, -1);
                INSERT INTO ReportDataDictionary VALUES (1, 'C', 'Zone Mean Air Temperature', 'DORM', 'Zone Timestep', NULL);
            """)
            c.executemany("INSERT INTO ReportData VALUES (?, 1, ?)", enumerate(values, 1))
            c.commit()
