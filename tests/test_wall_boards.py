"""Exercise the wall-only discovery, construction and isolation contract."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from agent.energyplus import wall_insulation as wall
from agent.energyplus.catalog import ModelError
from agent.energyplus.insulation import properties, FLUX
from agent.energyplus.measures import diagnostic_outputs, prepare_operations
from agent.research.doe import design
from agent.research.experiment_design import declining_directions
from agent.research.retrofit_options import strategy_label, planner_options
from agent.tools.registry import execute_tool


class WallBoards(TestCase):
    def setUp(self):
        self.stack = [dict(name=name, type="OS:Material", id=name, fields=[
            dict(field="Thickness",value=.1),dict(field="Conductivity",value=1)])
            for name in wall.read_json(wall.TAOYUAN_ENVELOPE_CONFIG)["wall_insulation"]["layers"]]
        self.surfaces = [dict(id=n) for n in ("A","B")]
        self.targets = [(dict(name=n,object_id=n,zone=z,construction="Wall"),self.stack,[])
                        for n,z in (("A","ROOM_Balcony"),("B","OTHER"))]
        for key, value in dict(opaque_targets=self.targets, outdoor_walls=self.surfaces,
                               retrofit_profile="taoyuan_20261227_r6",input_path=("seed",None)).items():
            self.enterContext(patch.object(wall,key,return_value=value))
        self.items = list(wall.whole_building_options(None))
        self.item = next(o for o in self.items if o["id"]=="wall-v1-mw-60")

    def test_catalog_and_tool(self):
        args = dict(model_id="ty",revision="v",outage_date="2026-08-09",start_hour=0,outage_hours=24)
        with patch("agent.tools.retrofit_options.get_model"), patch("agent.tools.retrofit_options.tree_digest",return_value="hash"):
            reply = execute_tool("list_wall_assemblies", json.dumps(args))
            self.assertIn("error",execute_tool("list_wall_assemblies",json.dumps(dict(args,thickness=.3))))
        self.assertFalse(reply["parameter"]["construction_approved"])
        self.assertIn("5.4.1",reply["parameter"]["site_limit"])
        self.assertEqual(len(reply["choices"]),9)
        self.assertEqual({c["r_band"] for c in reply["choices"]},{"low","medium","high"})
        self.assertEqual(len(reply["comparisons"]["fixed_thickness_mm"]["60"]),3)
        self.assertEqual(reply["parameter"]["thickness_basis"],"added")
        self.assertIn("全楼外墙新增",strategy_label(self.item))
        self.assertEqual(diagnostic_outputs(self.items,["ROOM"]),[["A",FLUX]])
        self.assertEqual(planner_options(self.items,["ROOM"])[0]["target"]["evaluation_members"][0]["name"],"A")
        rows = design(self.items,["wall_insulation"],"factorial",10,0)["designs"]
        self.assertEqual(len({tuple(r["ids"]) for r in rows}),10)

    def test_physics_and_dispatch(self):
        measure, op = prepare_operations({"measure":self.item},None)[0]
        board = op[1]
        self.assertEqual(board["conductivity_w_mk"],.0533)
        self.assertAlmostEqual(board["r_m2k_w"],.06/.0533,places=6)
        self.assertAlmostEqual(board["wall_u_est_w_m2k"],1/(.45+.06/.0533),places=5)
        self.assertEqual(board["capacity_kj_m2k"],7.056)
        with patch.object(wall,"edit_opaque_group") as edit:
            measure.apply("seed",op)
            self.assertEqual(edit.call_args.args[2:5],("Wall","insert_board",properties(board)))
        prior = [dict(option_id=o["id"], score=dict(delta=-o["parameter"]["value"]))
                 for o in self.items if o["id"] in ("wall-v1-mw-40","wall-v1-mw-60")]
        self.assertEqual(set(declining_directions(self.items,prior,{},self.items)),{"wall-v1-mw-80"})

    def test_invalid_parameters_and_scope(self):
        for key in ("density_kg_m3","specific_heat_j_kgk","conductivity_w_mk","thickness_mm",
                    "outdoor_factor","method","wall_u_est_w_m2k","material_id"):
            bad = deepcopy(self.item)
            bad["parameter"]["board"][key]=999
            with self.assertRaises(ModelError):
                wall.prepare(None,bad,legacy=False)
        for change in (lambda o:o.update(id="wall-v1-mw-200"), lambda o:o["target"]["members"].pop(),
                       lambda o:o["parameter"].update(value=.25), lambda o:o["target"].pop("scope")):
            bad=deepcopy(self.item)
            change(bad)
            with self.assertRaises(ModelError):
                wall.prepare(None,bad,legacy=False)
        self.surfaces.append(dict(id="unregistered"))
        self.assertFalse(list(wall.whole_building_options(None)))
        self.surfaces.pop()
        self.stack.reverse()
        self.assertFalse(list(wall.whole_building_options(None)))

    def test_readback_and_legacy(self):
        members, board = wall.prepare(None,self.item,legacy=False)
        old = [dict(name=m["name"],type=m["type"],properties=dict(thickness=.1,conductivity=1)) for m in self.stack]
        added = dict(name="new",type="OS:Material",properties=properties(board))
        new = [old[0],added,*old[1:]]
        def verify(layers):
            return wall.check_layer(old,layers,members[0],board,dict(material="new"))
        self.assertEqual(verify(new)["board_id"], self.item["id"])
        for index,key in [(0,"thickness"),(2,"conductivity"),*((1,k) for k in properties(board))]:
            bad=deepcopy(new)
            bad[index]["properties"][key] *= 2
            with self.assertRaises(ModelError):
                verify(bad)
        with self.assertRaises(ModelError):
            verify([old[0],old[1],added,old[2]])
        legacy = next(wall.building_options("wall_insulation","全楼外墙",members,"thickness",
                                            [.03],wall.member_baseline,"m"))
        with patch.object(wall,"historical_options",return_value=[legacy]):
            self.assertEqual(wall.prepare(None,legacy,legacy=False)[1],.03)

    def test_chat_choice_and_legacy_scope_isolation(self):
        request = dict(model_id="ty",revision="v",outage_date="2026-08-09",start_hour=0,outage_hours=24,
                       option_id=self.item["id"],baseline_sha256="hash",plan_id="test",
                       hypothesis="Check SET and conduction",reason="Matched thickness")
        result = dict(status="verified",candidate_id="exp",candidate_record="file",entry="model",
                      verification={"level":"translated_idf"})
        with patch("agent.tools.retrofit_options.resolve",return_value=(None,"hash",self.items,[])), \
             patch("agent.tools.retrofit_options.record_retrofit_plan",return_value={"record_path":"plan"}) as save, \
             patch("agent.tools.retrofit_options.build_experiment_model",return_value=result) as build:
            for change in (dict(option_id="wall-v1-mw-200"),dict(option_id="roof-v1-mw-60"),
                           dict(baseline_sha256="stale"),dict(conductivity=.01)):
                self.assertIn("error",execute_tool("build_registered_retrofit",json.dumps(request|change)))
            save.assert_not_called()
            built=execute_tool("build_registered_retrofit",json.dumps(request))
            self.assertEqual(built["parameter"],self.item["parameter"])
            self.assertEqual(build.call_args.args[0]["measure"],self.item)
            self.assertEqual(save.call_args.args[0]["plan"]["candidate"],self.item)

    def test_measured_surface_and_missing_output(self):
        from agent.metrics.measure_verification import measure_diagnostics
        row = dict(key="A",status="measured",flux_wh_m2={"baseline":{},"candidate":{}},changed_hours=0)
        with patch("agent.metrics.measure_verification.load_simulation_result") as load, \
             patch("agent.metrics.measure_verification.compare_diagnostics",return_value={"outputs":[row]}) as compare:
            load.return_value.settings={"diagnostic_outputs":[["A",FLUX]]}
            load.return_value.outage_window.return_value=(0,1,2)
            evidence=measure_diagnostics({}, {}, self.item)
            self.assertFalse(evidence["wall_response"]["flux_changed"])
            self.assertEqual(compare.call_args.args[2],[("A",FLUX)])
            row["status"]="unavailable"
            with self.assertRaises(ModelError):
                measure_diagnostics({}, {}, self.item)
