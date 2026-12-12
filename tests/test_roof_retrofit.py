import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from agent.energyplus.catalog import ModelError, ModelRevision
from agent.energyplus.measures import REGISTRY
from agent.energyplus.roof_insulation import approved_roofs, verify_roof_insulation
from agent.research.outage_study import OutageDriver, OutageSettings, remaining_strategies
from agent.research.retrofit_options import option, selected_option
from agent.research.study_scores import SCORE_METHOD


class RoofRetrofitTest(unittest.TestCase):
    def test_execution_rejects_unknown_and_tried_ids_but_accepts_another_of_the_same_type(self):
        target = {"name": "Roof", "object_id": "roof-handle"}
        earlier = option("roof_insulation", target, "thickness", 0.05, 0.03, "m")
        next_roof = option("roof_insulation", target, "thickness", 0.075, 0.03, "m")
        contract = {"candidates": [earlier, next_roof]}
        rounds = [{"option_id": earlier["id"], "phase": "completed"}]
        self.assertEqual(selected_option(contract, rounds, {"option_id": next_roof["id"]}), next_roof)
        with self.assertRaisesRegex(ModelError, "已试验"):
            selected_option(contract, rounds, {"option_id": earlier["id"]})
        with self.assertRaisesRegex(ModelError, "冻结"):
            selected_option(contract, rounds, {"option_id": "invented-roof"})

    def test_approval_requires_the_exterior_roof_material_and_selected_zone(self):
        def obj(name, kind, *fields):
            return {"id": name, "name": name, "type": kind, "fields": [
                {"field": label, "value": value, "references": [{"id": value}] if reference else []}
                for label, value, reference in fields
            ]}

        root = Path("/fixture/taoyuan_11a_b_l0/taoyuan_20261124_105137")
        model = ModelRevision(root, root / "model.osw", {})
        records = [
            obj("Surface 814", "OS:Surface", ("Surface Type", "RoofCeiling", False),
                ("Outside Boundary Condition", "Outdoors", False), ("Construction Name", "L1 Flat Concrete Roof Proxy", True),
                ("Space Name", "Room", True)),
            obj("Room", "OS:Space", ("Thermal Zone Name", "DORM", True)),
            obj("DORM", "OS:ThermalZone"),
            obj("L1 Flat Concrete Roof Proxy", "OS:Construction", ("Layer", "Roof Insulation Best-Practice Proxy", True)),
            obj("Roof Insulation Best-Practice Proxy", "OS:Material", ("Thickness", 0.03, False), ("Conductivity", 0.04, False)),
        ]
        with (patch("agent.energyplus.roof_insulation.input_path", return_value=(root / "seed.osm", "source")),
              patch("agent.energyplus.roof_insulation.read_input", return_value={"objects": records})):
            self.assertEqual(approved_roofs(model, ["dorm"])[0]["allowed_thickness_m"], [0.05, 0.075, 0.1])
            self.assertEqual(approved_roofs(model, ["OTHER"]), [])
            records[-1]["fields"][0]["value"] = 0.04
            self.assertEqual(approved_roofs(model, ["DORM"]), [])

    def test_verification_rejects_a_change_to_another_roof_binding(self):
        original = {"construction": "Shared", "materials": [
            {"name": "Insulation", "properties": {"thickness": 0.03}},
        ]}
        changed = {"construction": "Cloned", "materials": [
            {"name": "Isolated", "properties": {"thickness": 0.075}},
        ]}
        target, neighbor = ("OS:Surface", "A"), ("OS:Surface", "B")
        roof = {"name": "A", "layer_index": 0, "construction": "Shared", "material": "Insulation", "thickness_m": 0.03}
        receipt = {"construction": "Cloned", "material": "Isolated"}
        with (patch("agent.energyplus.roof_insulation.verify_zone_link"),
              patch("agent.energyplus.roof_insulation.surface_bindings",
                    side_effect=[{target: original, neighbor: original}, {target: changed, neighbor: changed}])):
            with self.assertRaisesRegex(ModelError, "Other construction bindings changed: B"):
                verify_roof_insulation(Path("base.osm"), Path("edited.osm"), roof, 0.075, receipt)

    def test_two_rounds_pass_window_results_into_roof_selection_and_build(self):
        window = option("window_glazing", {"name": "Window", "object_id": "window-handle", "zone": "DORM",
                                          "glazing": {"u_factor": 3.0, "shgc": 0.6}}, "shgc", 0.35, 0.6, "1")
        alternative_window = option("window_glazing", window["target"], "shgc", 0.25, 0.6, "1")
        roof = option("roof_insulation", {"name": "Roof", "object_id": "roof-handle", "zone": "DORM",
                                         "thickness_m": 0.03, "material": "Insulation", "material_id": "material-handle",
                                         "parameter_source": "model parameters"}, "thickness", 0.075, 0.03, "m")
        driver = OutageDriver.__new__(OutageDriver)
        driver.folder = Path(self.enterContext(TemporaryDirectory()))
        driver.state_path, driver.cancel_file = driver.folder / "state.json", driver.folder / ".stop"
        driver.baseline = SimpleNamespace(folder=driver.folder)
        driver.annual_baseline = None
        driver.settings = OutageSettings.model_validate({"title": "test", "model_id": "dorm", "revision": "v1",
            "weather_id": "weather", "zones": ["DORM"], "outage_date": "2026-08-09", "resilience_index": "HI", "max_rounds": 2})
        fields = {"degree_hours_c_h": 60, "exceedance_duration_h": 9, "peak_index_c": 35,
                  "time_to_first_exceedance_h": 4, "recovery_time_h": 3}
        driver.frozen = {"baseline": {"model_id": "dorm"}, "baseline_sha256": "frozen",
                         "planner": {"policy": "model"}, "score_method": SCORE_METHOD,
                         "candidates": [window, alternative_window, roof], "measure_schema": 1}
        driver.state = {"study_id": "test", "status": "ready", "max_rounds": 2, "rounds": [],
                        "baseline": {"metrics_record": "baseline-metrics.json", "run": {"run_id": "baseline"},
                                     "score": {"score": 85, "zones": {"DORM": {"burden": 0.0}}}, "metrics": fields}}
        builder_calls, proposal_calls = [], []

        def build(args, **kwargs):
            self.assertEqual(kwargs["frozen_option"], args["measure"])
            builder_calls.append((args, REGISTRY[args["measure"]["type"]].apply.__module__))
            return {"verification": {}}

        def ask(title, _, evidence):
            if title == "评价与反思":
                return "上一轮玻璃改造的超限度时降低，屋面路径仍待比较。"
            if len(evidence["history"]) == 2:
                self.assertEqual(evidence["history"][-1]["measure_type"], "roof_insulation")
                chosen = alternative_window
            elif evidence["history"]:
                prior = evidence["history"][0]
                self.assertEqual(prior["evaluation"], "evaluation-1.json")
                self.assertEqual(prior["metrics"][0]["delta"], -1)
                self.assertEqual({group["type"] for group in evidence["candidates"]}, {"window_glazing", "roof_insulation"})
                self.assertNotIn(window["id"], {choice["candidate_id"] for group in evidence["candidates"]
                                                for choice in group["choices"]})
                chosen = roof
            else:
                self.assertEqual({group["type"] for group in evidence["candidates"]}, {"window_glazing", "roof_insulation"})
                chosen = window
            return json.dumps({"candidate_id": chosen["id"], "hypothesis": "超限度时下降", "reason": "检验传热路径"})

        def simulate(step):
            step["run"] = {"run_id": f"run-{step['round']}"}
            return {"metrics_record": f"metrics-{step['round']}.json", "metrics": {"zones": {"DORM": {"HI": fields}}}}

        def compare(values):
            number = values["candidate"]["run_id"][-1]
            return {"evaluation_record": f"evaluation-{number}.json", "conclusion": "observed_improvement",
                    "metrics": {"DORM": {"HI": {key: {"baseline": value, "candidate": value - 1, "delta": -1,
                                                     "status": "improved"} for key, value in fields.items()}}}}

        run = SimpleNamespace(reference={"run_id": "baseline"}, audit={}, comparison_settings={})
        with (patch("agent.research.outage_study.tree_digest", return_value="frozen"),
              patch("agent.research.outage_study.find_saved_plan", return_value=None),
              patch("agent.research.outage_study.load_simulation_result", return_value=run),
              patch("agent.research.outage_study.evaluate_retrofit", side_effect=compare),
              patch("agent.research.outage_study.record_retrofit_plan", side_effect=lambda args, **_: proposal_calls.append(args) or {}),
              patch("agent.research.outage_study.build_experiment_model", side_effect=build),
              patch("agent.research.outage_study.verify_submitted", return_value={}),
              patch("agent.research.outage_study.measure_diagnostics", return_value={"outputs": []}),
              patch.object(driver, "ask", side_effect=ask), patch.object(driver, "simulate", side_effect=simulate)):
            driver.drive()

        self.assertEqual(driver.state["status"], "completed")
        self.assertEqual(builder_calls[0], ({**builder_calls[0][0], "measure": window}, "agent.energyplus.glazing"))
        self.assertEqual(builder_calls[1], ({**builder_calls[1][0], "measure": roof}, "agent.energyplus.roof_insulation"))
        self.assertEqual(proposal_calls[1]["plan"]["candidate"], roof)
        self.assertEqual(proposal_calls[1]["plan"]["experiment_evidence"]["previous_evaluation"], "evaluation-1.json")
        self.assertEqual(len(builder_calls), 2)
        self.assertEqual(driver.state["next_hypothesis"]["option_id"], alternative_window["id"])
        self.assertEqual(remaining_strategies(driver.frozen, driver.state), 1)
