import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.tools.registry import execute_tool


class ModelToolsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", self.root))

    def put_json(self, relative_path, value):
        file = self.root / relative_path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value), encoding="utf-8")

    def call(self, tool, **values):
        return execute_tool(tool, json.dumps(values))

    def test_discover_and_query_native_model_with_pagination(self):
        self.enterContext(patch("agent.energyplus.native.energyplus_executable", return_value=None))
        self.put_json("building/v1/design.epJSON", {"Zone": {"A": {"multiplier": 2, "volume": 20}, "B": {}}})
        self.assertEqual(self.call("list_models")["models"][0]["entry"], "design.epJSON")
        summary = self.call("inspect_model", model_id="building")
        self.assertEqual(summary["source"]["stage"], "native_input")
        self.assertEqual(summary["summary"]["thermal_zones"], 2)
        page = self.call("query_model_objects", model_id="building", object_type="zone", limit=1)
        self.assertEqual(page["next_offset"], 1)
        query = self.call("query_model_objects", model_id="building", object_id=page["objects"][0]["id"], field_limit=1)
        self.assertEqual(query["objects"][0]["next_field_offset"], 1)
        self.assertEqual(query["objects"][0]["fields"][0]["value"], 2)
        self.assertIn("error", self.call("query_model_objects", model_id="building", limit=True))

    def test_archived_solver_view_survives_missing_osm_seed(self):
        self.put_json("building/v1/manifest.json", {"entry": "model.osw", "solver_input": "solver/input.epJSON"})
        self.put_json("building/v1/model.osw", {
            "seed_file": "seed.osm", "weather_file": "climate.epw", "steps": [{"measure_dir_name": "test"}],
        })
        self.put_json("building/v1/solver/input.epJSON", {"Zone": {"A": {}}})
        source = self.call("inspect_model", model_id="building")
        self.assertIn("error", source)
        self.assertEqual(source["workflow"]["seed"]["status"], "missing")
        solver = self.call("inspect_model", model_id="building", view="solver")
        self.assertEqual(solver["source"]["stage"], "archived_solver_input")
        self.assertEqual(solver["missing_dependencies"], 3)
        both = self.call("inspect_model", model_id="building", view="both")["views"]
        self.assertEqual(both["source"]["error"], source["error"])
        self.assertEqual(both["solver"]["source"], solver["source"])

    def test_overview_compares_source_and_archived_settings(self):
        self.enterContext(patch("agent.energyplus.native.energyplus_executable", return_value=None))
        self.put_json("building/v1/manifest.json", {"entry": "design.epJSON", "solver_input": "solver.epJSON"})
        self.put_json("building/v1/design.epJSON", {
            "Timestep": {"Design": {"number_of_timesteps_per_hour": 4}},
            "RunPeriod": {f"Run {number}": {"begin_month": number, "unselected": "omit"} for number in range(1, 6)},
        })
        self.put_json("building/v1/solver.epJSON", {
            "Timestep": {"Actual": {"number_of_timesteps_per_hour": 6}},
            "Output:Meter": {"Meter": {"key_name": "Electricity:Facility", "reporting_frequency": "Timestep"}},
        })

        views = self.call("inspect_model", model_id="building", view="both")["views"]
        for view, filename, timesteps in (("source", "design.epJSON", 4), ("solver", "solver.epJSON", 6)):
            report = views[view]
            self.assertEqual(report["source"]["file"], filename)
            field = report["settings"]["Timestep"]["objects"][0]["fields"][0]
            self.assertEqual((field["value"], field["source"]), (timesteps, "explicit"))
        periods = views["source"]["settings"]["RunPeriod"]
        self.assertEqual(periods["count"], 5)
        self.assertEqual(len(periods["objects"]), 3)
        self.assertEqual([field["field"] for field in periods["objects"][0]["fields"]], ["begin_month"])
        self.assertIn("Output:Meter", views["solver"]["settings"])

    def test_query_returns_requested_fields_without_id_lookups(self):
        self.enterContext(patch("agent.energyplus.native.energyplus_executable", return_value=None))
        self.put_json("building/v1/design.epJSON", {"Zone": {
            "A": {"ceiling_height": 3, "multiplier": 2, "volume": 40},
            "B": {"ceiling_height": 4, "multiplier": 5, "volume": 50},
        }})
        args = {"model_id": "building", "object_type": "Zone"}
        result = self.call("query_model_objects", **args, field_names=["Ceiling Height", "multiplier"], field_limit=1)
        self.assertEqual(result["total_matches"], 2)
        for obj, height in zip(result["objects"], (3, 4), strict=True):
            self.assertEqual(obj["fields"], [{"field": "ceiling_height", "value": height, "source": "explicit"}])
            self.assertEqual((obj["total_fields"], obj["next_field_offset"]), (2, 1))
        self.assertIn("error", self.call("query_model_objects", **args, field_names=[1]))
        self.assertIn("error", self.call("query_model_objects", **args, field_names=["volume"] * 13))

    def test_reject_paths_outside_revision_and_ambiguous_versions(self):
        self.put_json("building/v1/manifest.json", {"entry": "../../other.epJSON"})
        self.put_json("building/v2/design.epJSON", {"Zone": {"A": {}}})
        listing = self.call("list_models")
        self.assertEqual([model["revision"] for model in listing["models"]], ["v2"])
        self.assertIn("leaves the revision", listing["issues"][0]["error"])
        self.assertIn("Select a revision", self.call("inspect_model", model_id="building")["error"])
        self.assertIn("error", self.call("inspect_model", model_id="../building"))
