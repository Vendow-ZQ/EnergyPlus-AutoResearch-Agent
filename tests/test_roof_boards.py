"""Roof board choice, controlled comparisons, and physical read-back."""
from copy import deepcopy
from datetime import datetime
import json
import unittest
from unittest.mock import patch

from agent.energyplus import roof_insulation as roof, roof_boards as boards
from agent.energyplus.catalog import ModelError
from agent.research.doe import design
from agent.research.experiment_design import declining_directions
from agent.research.retrofit_options import planner_history
from agent.tools.registry import execute_tool


class RoofBoards(unittest.TestCase):
    def setUp(self):
        self.members = [dict(name=n, zone=n, object_id=n, construction="flat", material="proxy",
                             layer_index=1, conductivity_w_mk=.04, thickness_m=.03, allowed_thickness_m=[.05,.075,.1])
                        for n in ("A", "B")]
        self.stack = [dict(name="slab", properties=dict(thickness=.05, conductivity=1)),
                      dict(name="proxy", properties=dict(thickness=.03, conductivity=.04,
                                                         specificheat=1000, density=25)),
                      dict(name="finish", properties=dict(thickness=.05, conductivity=1))]
        bindings = {("OS:Surface", n): dict(materials=deepcopy(self.stack)) for n in ("A","B")}
        self.bindings = bindings
        for name, value in (("building_roofs", self.members), ("surface_bindings", bindings),
                            ("input_path", ("file", None))):
            mock = patch.object(roof, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.items = list(roof.whole_building_options(None))
        self.item = next(o for o in self.items if o["id"] == "roof-v1-mw-75")

    def test_design_and_tool(self):
        design_rows = design(self.items, ["roof_insulation"], "factorial", 10, 1)["designs"]
        self.assertEqual(len({tuple(r["ids"]) for r in design_rows}), 10)
        args = dict(model_id="ty", revision="r", outage_date="2026-08-09", start_hour=0, outage_hours=24)
        with patch("agent.tools.retrofit_options.resolve",
                   return_value=(None, "sha", self.items, [dict(type="roof_insulation")])):
            reply = execute_tool("list_roof_assemblies", json.dumps(args))
            self.assertIn("error", execute_tool("list_roof_assemblies", json.dumps(dict(args, density=80))))
        self.assertEqual({o["r_band"] for o in reply["choices"]}, {"low","medium","high"})
        self.assertEqual(len(reply["comparisons"]["fixed_thickness_mm"]["75"]),3)
        self.assertEqual(len(reply["comparisons"]["fixed_material"]["mw"]),3)
        result = roof.prepare(None, self.item, legacy=False)[1]
        self.assertEqual(result["mass_kg_m2"], 9)
        self.assertEqual(result["capacity_kj_m2k"], 7.56)
        self.assertAlmostEqual(result["r_m2k_w"], .075/.041, places=6)
        self.assertAlmostEqual(result["roof_u_est_w_m2k"], 1/(.25+.075/.041), places=5)
        self.assertEqual(result["baseline_u_est_w_m2k"], 1)

    def test_invalid_inputs(self):
        for key in ("density_kg_m3","conductivity_w_mk","specific_heat_j_kgk","thickness_mm","roof_u_est_w_m2k"):
            bad = deepcopy(self.item)
            bad["parameter"]["board"][key] = 999
            with self.assertRaises(ModelError):
                roof.prepare(None, bad, legacy=False)
        for change in (lambda o: o.update(id="roof-v1-mw-200"),
                       lambda o: o["parameter"].update(value=.2),
                       lambda o: o["target"]["members"].pop()):
            bad = deepcopy(self.item)
            change(bad)
            with self.assertRaises(ModelError):
                roof.prepare(None, bad, legacy=False)
        self.bindings["OS:Surface","A"]["materials"][0]["properties"]["thickness"] = .2
        self.assertFalse(list(roof.whole_building_options(None)))
        with patch.object(roof, "building_roofs", return_value=[]):
            self.assertFalse(list(roof.whole_building_options(None)))

    def test_readback_and_legacy(self):
        old = dict(construction="flat", materials=self.stack)
        legacy = next(roof.building_options("roof_insulation","全楼外露屋面", self.members,
                                            "thickness", [.05], roof.member_baseline,"m"))
        self.assertEqual(roof.prepare(None, legacy, legacy=False)[1], .05)
        board = self.item["parameter"]["board"]
        new = dict(construction="added", materials=[self.stack[0], dict(name="board",properties=boards.properties(board)), self.stack[2]])
        receipt = dict(construction="added",material="board")
        def verify(actual):
            return roof.verify_layer(old, actual, self.members[0], board, receipt)
        self.assertEqual(verify(new)["board_id"], self.item["id"])
        for layer, key in [(0,"thickness"), *((1,k) for k in boards.FIELDS)]:
            bad = deepcopy(new)
            bad["materials"][layer]["properties"][key] *= 2
            with self.assertRaises(ModelError):
                verify(bad)

    def test_feedback_and_flux(self):
        prior = [dict(option_id=o["id"], parameter=o["parameter"], metrics=[], score=dict(candidate=1, delta=-o["parameter"]["value"]))
                 for o in self.items if o["id"] in ("roof-v1-mw-50","roof-v1-mw-75")]
        self.assertEqual(set(declining_directions(self.items,prior,{},self.items)), {"roof-v1-mw-100"})
        self.assertEqual(planner_history(prior,compact=True)[0]["parameter"]["board"]["material_id"],"mw")
        times = [datetime(2026,8,9,h) for h in (6,18)]
        self.assertEqual(boards.heat_flux_summary(times,[10,-4],30),
                         dict(positive=5, negative=-2,net_06_18=5,net_18_06=-2))
        with self.assertRaises(ModelError):
            boards.heat_flux_summary(times,[0],30)

    def test_paired_evaluation_and_fallback_witness(self):
        from types import SimpleNamespace
        from agent.energyplus.measures import diagnostic_outputs
        from agent.metrics.measure_verification import paired_insulation_evidence, measure_diagnostics
        self.assertEqual(diagnostic_outputs(self.items, ["OtherFloor"]), [["A", boards.FLUX]])
        self.assertEqual(diagnostic_outputs(self.items, ["B"]), [["B", boards.FLUX]])
        run = SimpleNamespace(reference={"candidate_id":"study","run_id":"test"},
                              settings={"model":{"operations":{"measure":self.item},
                                                  "verification":{"measures":{"roof_insulation":{}}}}},
                              artifact_paths=lambda: (None,"input"))
        with (patch("agent.metrics.measure_verification.implementation") as lookup,
              patch("agent.metrics.measure_verification.measure_diagnostics") as diagnostics):
            lookup.return_value.verify.return_value = {"target_count":2}
            self.assertEqual(paired_insulation_evidence(run,run)["verified_roofs"],2)
            diagnostics.assert_called_once_with(run.reference,run.reference,self.item)
        with (patch("agent.metrics.measure_verification.load_simulation_result") as load,
              patch("agent.metrics.measure_verification.compare_diagnostics",return_value={"outputs":[]})):
            load.return_value.outage_window.return_value = (0,1,2)
            with self.assertRaises(ModelError):
                measure_diagnostics({}, {}, self.item)
