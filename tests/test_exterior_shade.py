"""Fixed exterior shading across split and unsplit window openings."""
import json
from copy import deepcopy
from unittest import TestCase

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.exterior_shade import openings, prepare, matching_plate, rectangle, transform
from agent.energyplus.measures import diagnostic_outputs, prepare_operations
from agent.energyplus.scenario_runs import diagnostic_conditions
from agent.energyplus.taoyuan_controls import EVENT
from agent.research.design_space import discover
from agent.research.doe import design
from agent.research.experiment_design import family
from agent.tools.registry import execute_tool


class ExteriorShadeTest(TestCase):
    def test_joints(self):
        # Arbitrary labels, several contiguous panels and a separate window on the same wall.
        rows = [dict(name=f"随机 {i}",zone="B",parent="W",sill=0,
                     top_edge=[[i,0,1],[i+1,0,1]],outward_xy=[0,1]) for i in [4,0,2,1,7]]
        spans = list(openings(rows))
        self.assertEqual([{p[0] for _,p in ends} for ends in spans],[{0,3},{4,5},{7,8}])
        with self.assertRaises(ModelError):
            list(openings(rows+rows[:1]))
        rows[1]["top_edge"][1][0] += .1
        with self.assertRaises(ModelError):
            list(openings(rows))

    def test_rotated_space_and_invalid_shape(self):
        origin = [10,20,5,90]
        quad = [[0,0,0],[2,0,0],[2,0,2],[0,0,2]]
        points = [transform(p,origin) for p in quad]
        top,sill = rectangle(points,[1,0],"Any")
        self.assertEqual(sill,5)
        self.assertEqual([p[1] for p in top],[20,18])
        for a,b in zip(transform(points[1],origin,inverse=True),quad[1]):
            self.assertAlmostEqual(a,b)
        with self.assertRaises(ModelError):
            rectangle(points[:3],[1,0],"Unsupported")
        with self.assertRaises(ModelError):
            rectangle(points[:3]+[[10,19,7]],[1,0],"Trapezoid")

    def test_existing_plate(self):
        row = dict(name="X",top_edge=[[0,0,2],[2,0,2]],sill=0,outward_xy=[0,1])
        old = dict(name="random plate",scheduled=False,kind="Space",
                   points=[[0,0,2],[2,0,2],[2,.2,2],[0,.2,2]])
        plate = matching_plate(row,row["top_edge"][0],[old])
        self.assertAlmostEqual(plate["depth"],.2)
        with self.assertRaises(ModelError):
            matching_plate(row,row["top_edge"][0],[old,old])
        with self.assertRaises(ModelError):
            matching_plate(row,row["top_edge"][0],[dict(old,scheduled=True)])

    def test_r6_choices(self):
        args = dict(model_id="taoyuan_11a_b_l0",revision="taoyuan_20261227_r6",
                    outage_date="2026-08-09",start_hour=0,outage_hours=24)
        try:
            model = get_model(args["model_id"],args["revision"])
        except ModelError:
            self.skipTest("Requires a registered local R6 model")
        reply = execute_tool("list_exterior_shading",json.dumps(args))
        self.assertEqual(reply["target"]["opening_count"],141)
        self.assertEqual(reply["target"]["count"],401)
        self.assertEqual(len(reply["choices"]),9)
        self.assertEqual(len(reply["comparisons"]["fixed_depth_m"]["0.6"]),3)
        self.assertEqual(len(reply["comparisons"]["fixed_form"]["top"]),3)
        self.assertIn("error",execute_tool("list_exterior_shading",json.dumps(dict(args,depth=8))))
        items,_ = discover(model,EVENT,only="window_shading")
        self.assertEqual(len(set(map(family,items))),3)
        self.assertEqual(len(design(items,["window_shading"],"factorial",10,1)["designs"]),10)
        self.assertEqual({r["option_id"] for r in reply["choices"]},{o["id"] for o in items})
        for item in items:
            prepared = prepare(item)
            name = item["parameter"]["shade"]["id"]
            self.assertEqual(len(prepared["windows"]),{"top":401,"box":683,"fins":282}[name])
            self.assertFalse(any(p["name"].startswith("Aperture_") and p["part"].startswith("fin")
                                 for p in prepared["windows"]))
        outputs = diagnostic_outputs(items,["TZ_F05_B518"])
        self.assertEqual(len(outputs),6)
        self.assertEqual(diagnostic_conditions(dict(diagnostic_outputs=outputs))["shadow"],"PixelCounting512")
        other = deepcopy(items[-1])
        other["parameter"]["shade"]["depth_m"] = 6
        with self.assertRaises(ModelError):
            prepare_operations(dict(measure=other),model)
