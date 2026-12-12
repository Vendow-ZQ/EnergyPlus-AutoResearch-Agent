import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.energyplus.catalog import ModelError, read_json
from agent.energyplus.experiment import experiment_folder
from agent.research.application import run_study, start_study, study_status
from agent.research.store import save_json, study_path
from agent.workspace import candidate_path, display_path


class ResearchStudyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", self.root / "models"))
        self.baseline = self.root / "models/dorm/v1"
        self.baseline.mkdir(parents=True)
        save_json(self.baseline / "manifest.json", {"entry": "model.osw"})
        save_json(self.baseline / "manifest.json", {"entry": "model.osw"})
        save_json(self.baseline / "model.osw", {"seed_file": "seed.osm"})
        save_json(self.baseline / "seed.osm", {"u_factor": 5.8, "shgc": 0.7, "visible_transmittance": 0.6})
        self.case = self.root / "case.json"
        self.metric = "degree_hours_above_threshold_c_h"
        save_json(self.case, {"model_id": "dorm", "revision": "v1", "scenario": "summer",
                              "zone": "Dorm", "window": "Window", "threshold_c": 28.0,
                              "metric": self.metric, "max_rounds": 2, "first_variant": "mid",
                              "variants": [{"id": "low", "shgc": 0.25}, {"id": "mid", "shgc": 0.35},
                                           {"id": "high", "shgc": 0.45}]})
        self.enterContext(patch("agent.research.application.window_glazing", side_effect=lambda model, _name:
                                read_json(model.folder / "seed.osm")))
        self.enterContext(patch("agent.research.application.set_window_glazing", side_effect=self.edit))
        self.launch = self.enterContext(patch("agent.research.application.run_energyplus_experiment",
                                             side_effect=self.submit))

    def edit(self, args):
        seed = candidate_path(args["candidate_id"]) / "model/seed.osm"
        current = read_json(seed)
        save_json(seed, {**current, "shgc": args["shgc"]})
        return {"status": "edited", "path": display_path(seed), "object_id": "fixture-window"}

    def submit(self, args, *, baseline_model):
        self.assertEqual(read_json(baseline_model.folder / "seed.osm")["shgc"], 0.7)
        folder = experiment_folder(args["candidate_id"], args["experiment_id"])
        folder.mkdir(parents=True)
        record = {"status": "running", "result": display_path(folder / "result.json")}
        save_json(folder / "result.json", record)
        return record

    def finish(self, step, value=35.0, *, available=True):
        folder = experiment_folder(step["candidate_id"], step["experiment_id"])
        evaluation = ({"status": "available", "zone": "Dorm", "threshold_c": 28.0,
                       "baseline": {self.metric: 50.0}, "candidate": {self.metric: value}}
                      if available else {"status": "unavailable", "reason": "Missing SQL"})
        save_json(folder / "result.json", {"status": "completed", "evaluation": evaluation,
                                           "result": display_path(folder / "result.json")})

    def test_resume_looks_up_existing_job_and_uses_first_round_evidence(self):
        start_study("trial", self.case, policy="reference", profile="default", model=None)
        save_json(self.baseline / "seed.osm", {"shgc": 0.9})
        first = run_study("trial", wait=False)
        step = first["rounds"][0]
        # Simulate interruption after the worker starts but before the driver records that it is waiting.
        step["phase"] = "prepared"
        save_json(study_path("trial") / "state.json", first)
        recovered = run_study("trial", wait=False)
        self.assertEqual(recovered["rounds"][0]["candidate_id"], step["candidate_id"])
        self.assertEqual(self.launch.call_count, 1)

        self.finish(step)
        second = run_study("trial", wait=False)["rounds"][1]
        self.assertEqual(second["variant"]["id"], "low")
        self.assertEqual(second["based_on"]["candidate_id"], step["candidate_id"])
        self.assertEqual(second["based_on"]["comparison"]["delta"], -15.0)
        self.finish(second, 20.0)
        final = run_study("trial", wait=False)
        self.assertEqual((final["status"], final["best_round"]), ("completed", 2))
        self.assertEqual(run_study("trial", wait=False), final)
        self.assertEqual(self.launch.call_count, 2)

    def test_model_planner_validates_choice_and_can_retry_without_resubmission(self):
        with patch("agent.research.application.load_config") as config:
            config.return_value.model = "test-model"
            start_study("trial", self.case, policy="model", profile="default", model=None)
        self.finish(run_study("trial", wait=False)["rounds"][0])
        with patch("agent.research.planner.open_model") as model:
            client = model.return_value.__enter__.return_value
            client.complete.side_effect = ['{"variant_id":"mid","reason":"duplicate"}',
                                           '{"variant_id":"high","reason":"验证较高 SHGC 的权衡。"}']
            with self.assertRaisesRegex(ModelError, "unused variant"):
                run_study("trial", wait=False)
            self.assertEqual(study_status("trial")["status"], "paused")
            self.assertEqual(self.launch.call_count, 1)
            second = run_study("trial", wait=False)["rounds"][1]
            self.assertEqual(second["variant"]["id"], "high")
            observation = json.loads(client.complete.call_args.args[0][1]["content"])
            self.assertEqual(observation["first_result"]["delta"], -15.0)
        self.assertEqual(self.launch.call_count, 2)

    def test_missing_evaluation_stops_without_starting_another_round(self):
        start_study("trial", self.case, policy="reference", profile="default", model=None)
        self.finish(run_study("trial", wait=False)["rounds"][0], available=False)
        state = run_study("trial", wait=False)
        self.assertEqual((state["status"], state["stop_reason"]), ("failed", "Missing SQL"))
        self.assertEqual(len(state["rounds"]), 1)
        self.assertEqual(self.launch.call_count, 1)
