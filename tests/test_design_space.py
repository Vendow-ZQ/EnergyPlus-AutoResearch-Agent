import json
from collections import Counter
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.measures import prepare_operations
from agent.research.design_space import discover
from agent.research.doe import design, discrete_lhs
from agent.energyplus.taoyuan_controls import EVENT
from agent.tools.registry import execute_tool


def options():
    return [{"id": f"{k}-{i}", "type": k, "target": {"object_id": k, "scope": "whole_building"},
             "parameter": {"name": k, "value": i, "baseline": 0, "unit": "1"}}
            for k, n in (("window_glazing", 9), ("roof_insulation", 4), ("wall_insulation", 4))
            for i in range(1, n)]


class ResearchDesignTest(TestCase):
    def test_latin_permutation_and_reproducibility(self):
        rows = discrete_lhs([9]*5, 9, 42)
        self.assertEqual(rows, discrete_lhs([9]*5, 9, 42))
        for col in zip(*rows):
            self.assertEqual(sorted(col), list(range(9)))

    def test_projected_doe_is_not_authorization(self):
        keys = ["window_glazing", "roof_insulation"]
        full = design(options(), keys, "factorial", 36, 42)
        self.assertEqual(Counter(p["route"] for p in full["designs"]),
                         dict(control=1, single=11, native_pair=24))
        for method in ("lhs", "random"):
            sample = design(options(), keys, method, 9, 42)
            self.assertEqual(len({tuple(p["ids"]) for p in sample["designs"]}), 9)
        wall = design(options(), [keys[0],"wall_insulation"], "factorial", 36, 42)
        self.assertEqual(sum(p["route"] == "review_required" for p in wall["designs"]), 24)
        for names, n in [(keys, 37), (keys, 5), (keys*2, 1), (["pcm"], 4)]:
            with self.assertRaises(ModelError):
                design(options(), names, "factorial", n, 42)

    def test_stale_option_does_not_write_plan(self):
        request = dict(model_id="dorm", revision="v1", outage_date="2026-08-09", start_hour=0,
                       outage_hours=24, plan_id="trial", option_id="window_glazing-1",
                       baseline_sha256="old", hypothesis="test", reason="reason")
        with patch("agent.tools.retrofit_options.resolve", return_value=(None,"new",options(),[])), \
             patch("agent.tools.retrofit_options.record_retrofit_plan") as save:
            for extra in ({}, {"option_id":"made-up", "baseline_sha256":"new"}):
                result = execute_tool("build_registered_retrofit", json.dumps(request | extra))
                self.assertIn("error", result)
            save.assert_not_called()

    def test_current_taoyuan_permissions(self):
        try:
            model = get_model("taoyuan_11a_b_l0", "taoyuan_20261217_031115")
        except ModelError as exc:
            self.skipTest(str(exc))
        items, rows = discover(model, EVENT)
        self.assertEqual(len(rows), 12)
        self.assertEqual({o["type"]:o["target"]["count"] for o in items},
                         dict(window_glazing=141, roof_insulation=29, wall_insulation=198, reflective_roof=29,
                              window_shading=141, natural_ventilation=130))
        self.assertTrue(all(r["reason"] for r in rows if not r["enabled"]))
        other, _ = discover(model, EVENT | {"start_hour":12})
        self.assertNotIn("natural_ventilation", {o["type"] for o in other})
        for k in ("window_shading","wall_insulation","reflective_roof","natural_ventilation"):
            item = next(o for o in items if o["type"] == k)
            self.assertTrue(prepare_operations({"measure":item}, model))
            for key, value in (("value",999), ("unit","bogus")):
                bad = deepcopy(item)
                bad["parameter"][key] = value
                with self.assertRaises(ModelError):
                    prepare_operations({"measure":bad}, model)
            bad = deepcopy(item)
            bad["target"]["members"][0]["object_id"] = "wrong"
            with self.assertRaises(ModelError):
                prepare_operations({"measure":bad}, model, frozen_option=bad)

    def test_blind_replay_reveals_only_five_distinct_trials(self):
        from agent.research.policy_benchmark import play, POLICIES
        space = {f"{i}_{j}": (i/2,j/2) for i in range(3) for j in range(3) if i or j}
        traces = {}
        for policy in POLICIES:
            calls = []
            def reveal(k):
                self.assertNotIn(k, calls)
                calls.append(k)
                return sum(space[k])
            curve = play(space, reveal, policy, 7)
            self.assertEqual(len(calls), 5)
            self.assertEqual(curve, sorted(curve))
            traces[policy] = calls
        self.assertEqual(traces["lhs_random"][:3], traces["lhs_gp_ucb"][:3])
        self.assertEqual(traces["lhs_gp_permuted"][:3], traces["lhs_gp_ucb"][:3])

    def test_chat_rejects_unsupported_scenario(self):
        payload = dict(model_id="site", revision="v1", outage_date="2026-08-09", start_hour=11, outage_hours=24)
        self.assertIn("error", execute_tool("list_retrofit_options",json.dumps(payload)))
