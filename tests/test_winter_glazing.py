from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from agent.energyplus import glazing
from agent.energyplus.catalog import ModelError
from agent.research.doe import design
from agent.research.experiment_design import family
from agent.research.retrofit_options import planner_options, public_option, strategy_label


class WinterProducts(TestCase):
    def setUp(self):
        self.model = SimpleNamespace(manifest={}, folder=Path("taoyuan_11a_b_l0/taoyuan_20261217_031115"))
        self.window = dict(name="W1", object_id="abc", zone="Z1",
                           glazing=dict(u_factor=4.4, shgc=.5, visible_transmittance=.6))
        self.enterContext(patch.object(glazing, "building_windows", return_value=[self.window]))
        self.enterContext(patch.object(glazing, "input_path", return_value=(None,"openstudio_seed")))
        self.rows = list(glazing.whole_building_options(self.model))

    def test_library_and_planner(self):
        data = glazing.winter_products()
        self.assertTrue({"南玻", "信义", "台玻武汉"} <= {p["manufacturer"] for p in data})
        self.assertEqual(len(data), 31)
        data = glazing.representative_glazing()
        self.assertEqual(len(self.rows), len(data))
        self.assertEqual(len(set(i["id"] for i in self.rows)), len(data))
        choices = planner_options(self.rows)[0]["choices"]
        for item, choice in zip(self.rows, choices, strict=True):
            p = item["parameter"]["product"]
            self.assertEqual(choice["design_cell"], item["parameter"]["design_cell"])
            self.assertEqual(choice["product"]["assembly"], p["assembly"])
            self.assertIn(p["name"], strategy_label(public_option(item)))
            op = glazing.prepare(self.model, item, legacy=False)["windows"][0]
            for k in glazing.PROPERTIES:
                self.assertEqual(op[k], p[k])
                self.assertEqual(choice["product"][k], p[k])

    def test_same_shgc_different_u(self):
        products = [o for o in self.rows if o["parameter"]["design_cell"] in ("A1","B1")]
        self.assertEqual(products[0]["parameter"]["value"], products[1]["parameter"]["value"])
        self.assertNotEqual(family(products[0]), family(products[1]))
        space = design(products, ["window_glazing"], "factorial", 3, 1)
        self.assertEqual(len(space["designs"]), 3)
        for k in glazing.PROPERTIES:
            tampered = deepcopy(products[0])
            tampered["parameter"]["product"][k] += .01
            with self.assertRaises(ModelError):
                glazing.prepare(self.model, tampered, legacy=False)

    def test_frozen_pre_catalog_operation_keeps_existing_u_and_vt(self):
        item = deepcopy(self.rows[0])
        item["parameter"].pop("product")
        item["parameter"]["value"] = .2
        op = glazing.prepare(self.model, item, legacy=False)["windows"][0]
        self.assertEqual(op["u_factor"],4.4)
        self.assertNotIn("visible_transmittance", op)

    def test_constrained_factorial(self):
        grid = list(glazing.factorial_grid())
        self.assertEqual(len({row["target"] for row in grid}), 27)
        self.assertEqual([r["cell"] for r in grid if not r["equivalent_ok"]], ["C3"])
        self.assertTrue(all(r["energy_ok"] and r["resistance"] > 0 for r in grid))
        self.assertEqual([r["cell"] for r in grid if r["representative"]],
                         "A1 A2 A5 A6 A9 B1 B2 B4 B5 B6 B9 C1 C4 C6 C8 C9".split())
        for r in grid:
            self.assertAlmostEqual(r["direct"]+r["reflected"]+r["absorbed"], 1, places=5)
            p = r["representative"]
            if p:
                for k,x,t in zip(glazing.PROPERTIES,r["target"],(.20,.09,.09),strict=True):
                    self.assertLessEqual(abs(p[k]-x), t+1e-10)

    def test_frozen_product_outside_current_sample(self):
        old = next(p for p in glazing.winter_products() if p["id"] == "xinyi-gl05")
        self.assertNotIn(old, glazing.representative_glazing())
        item = deepcopy(self.rows[0])
        item["id"] = glazing.product_id(old)
        item["parameter"].update(product=old,value=old["shgc"])
        self.assertEqual(glazing.prepare(self.model,item,legacy=False)["windows"][0]["u_factor"],1.64)

    def test_audit_does_not_turn_neighbors_into_results(self):
        import csv
        from io import StringIO
        from agent.research.glazing_audit import export
        output = StringIO()
        export(output)
        rows = list(csv.DictReader(StringIO(output.getvalue())))
        self.assertEqual(len(rows), 27)
        self.assertEqual(sum(bool(r["越界项"]) for r in rows), 11)
        self.assertTrue(all(not r["SQL SHA256"] for r in rows))
        self.assertEqual(rows[20]["编号"], "C3")
        self.assertIn("暂停", rows[20]["构造核验"])

    def test_parametric_candidates_ignore_supplier_catalog(self):
        with patch.object(glazing, "winter_products", side_effect=AssertionError):
            grid = list(glazing.parametric_grid())
            self.assertEqual(len(grid), 27)
            self.assertEqual([c["cell"] for c in grid if not c["equivalent_ok"]], ["A3","B3","C2","C3"])
            self.assertEqual(len(self.rows), 23)
            for item in self.rows:
                p = item["parameter"]["product"]
                self.assertNotIn("manufacturer", p)
                self.assertEqual(p["kind"], "parametric")
                i = "ABC".index(p["cell"][0])
                j = int(p["cell"][1])-1
                op = glazing.prepare(self.model, item, legacy=False)["windows"][0]
                self.assertEqual([op[k] for k in glazing.PROPERTIES],
                                 [[1,3.4,5.8][i],[.2,.5,.8][j//3],[.2,.5,.8][j%3]])
            self.assertAlmostEqual(grid[17]["direct"], .741101, places=6)
            self.assertAlmostEqual(grid[26]["direct"], .73817, places=6)

    def test_thermal_search_keeps_one_per_pair_and_accepts_frozen_vt(self):
        import json
        hashes = json.loads(glazing.WINTER.with_name("glazing_parametric.json").read_text())["thermal_search_idf_sha256"]
        self.assertEqual(set(hashes), {"taoyuan_20261227_r6", "liyuan_20261227_r4"})
        for revision, digest in hashes.items():
            self.model.folder = Path(revision)
            with patch.object(glazing, "fingerprint", return_value=digest):
                rows = list(glazing.whole_building_options(self.model))
                self.assertEqual([o["parameter"]["design_cell"] for o in rows],
                                 "A2 A6 A9 B2 B6 B9 C1 C6 C9".split())
                frozen = next(o for o in self.rows if o["parameter"]["design_cell"] == "B4")
                self.assertEqual(glazing.prepare(self.model, frozen, legacy=False)["windows"][0]["visible_transmittance"], .2)
            with patch.object(glazing, "fingerprint", return_value="changed"):
                self.assertEqual(len(list(glazing.whole_building_options(self.model))), 23)

    def test_reject_disabled_or_mislabeled_glass(self):
        item = deepcopy(self.rows[0])
        item["parameter"]["design_cell"] = "A3"
        with self.assertRaises(ModelError):
            glazing.prepare(self.model, item, legacy=False)
        glass = list(glazing.parametric_grid())[2]["glass"]
        item["parameter"]["product"] = glass
        item["id"] = glazing.product_id(glass)
        with self.assertRaises(ModelError):
            glazing.prepare(self.model, item, legacy=False)
