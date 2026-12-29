from copy import deepcopy
from unittest import TestCase

from agent.energyplus.building_scope import BUILDING
from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.measures import diagnostic_outputs, prepare_operations
from agent.research.retrofit_options import available_options, frozen_options, option, planner_options, selected_option


TAOYUAN = "taoyuan_11a_b_l0", "taoyuan_20261124_105137"
LIYUAN = "liyuan_2_tower", "liyuan_20261111_131704"


class WholeBuildingRetrofitTest(TestCase):
    def registered(self, pair):
        try:
            return get_model(*pair)
        except ModelError as error:
            self.skipTest(f"Local registered model is required: {error}")

    def test_taoyuan_freezes_the_full_scope_independent_of_the_evaluation_zone(self):
        model = self.registered(TAOYUAN)
        options = frozen_options(model)
        self.assertEqual({(item["type"], item["target"]["count"]) for item in options},
                         {("window_glazing", 141), ("roof_insulation", 29), ("reflective_roof", 29), ("window_shading", 141)})
        self.assertTrue(all(item["target"]["scope"] == BUILDING for item in options))
        self.assertEqual({pair[0] for pair in diagnostic_outputs(options, ["TZ_F05_B518"])},
                         {"Surface 814", "Window_F05_B518"})
        for group in planner_options(options):
            self.assertGreater(group["target"]["count"], 1)
            self.assertNotIn("members", group["target"])
        detailed = {row["type"]: row for row in planner_options(options, ["TZ_F05_B518"])}
        windows = detailed["window_glazing"]
        self.assertNotIn("baseline", windows["parameter"])
        self.assertEqual(windows["target"]["baseline_distribution"],
                         [{"count": 140, "value": 0.3}, {"count": 1, "value": 0.7}])
        self.assertEqual(windows["target"]["evaluation_members"],
                         [{"name": "Window_F05_B518", "zone": "TZ_F05_B518", "baseline": 0.7}])
        for kind in ("roof_insulation", "reflective_roof"):
            self.assertEqual(detailed[kind]["target"]["evaluation_members"][0]["name"], "Surface 814")
        for kind in {item["type"] for item in options}:
            with self.subTest(measure=kind):
                full = next(item for item in options if item["type"] == kind)
                self.assertTrue(prepare_operations({"measure": full}, model, frozen_option=full))
                partial = deepcopy(full)
                partial["target"]["members"].pop()
                partial["target"]["count"] -= 1
                with self.assertRaisesRegex(ModelError, "every approved object"):
                    prepare_operations({"measure": partial}, model, frozen_option=partial)
        partial_change = deepcopy(next(item for item in options if item["type"] == "window_glazing"))
        partial_change["parameter"]["value"] += 0.01
        with self.assertRaisesRegex(ModelError, "glazing parameters"):
            prepare_operations({"measure": partial_change}, model, frozen_option=partial_change)

    def test_liyuan_balconies_cover_each_dorm_represented_by_floor_multipliers(self):
        model = self.registered(LIYUAN)
        options = frozen_options(model)
        shade = next(item for item in options if item["type"] == "balcony_shading")
        self.assertEqual((shade["target"]["count"], shade["target"]["represented_count"]), (28, 172))
        self.assertEqual(shade["parameter"]["baseline"], 1.2)
        target = planner_options([shade], ["TZ_F09_R01"])[0]["target"]
        self.assertEqual(target["evaluation_members"][0]["baseline"], 1.2)
        self.assertTrue(prepare_operations({"measure": shade}, model))
        self.assertIn(["BalconyDoor_F09_Bath01", "Surface Outside Face Sunlit Fraction"],
                      diagnostic_outputs(options, ["TZ_F09_R01"]))
        partial = deepcopy(shade)
        partial["target"]["members"].pop()
        partial["target"]["count"] -= 1
        with self.assertRaisesRegex(ModelError, "every approved object"):
            prepare_operations({"measure": partial}, model, frozen_option=partial)

    def test_building_study_rejects_a_local_option_but_historical_selection_still_works(self):
        local = option("roof_insulation", {"name": "One room", "object_id": "local"}, "thickness", .1, .03, "m")
        old = {"candidates": [local]}
        new = {**old, "measure_scope": BUILDING}
        step = {"option_id": local["id"]}
        self.assertEqual(selected_option(old, [step], step), local)
        self.assertEqual(available_options(new, []), [])
        with self.assertRaises(ModelError):
            selected_option(new, [step], step)
