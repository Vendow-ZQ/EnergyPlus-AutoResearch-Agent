"""Exercise whole-roof PV separately from the thermal search."""

from copy import deepcopy
from unittest import TestCase

from agent.energyplus import roof_pv
from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.measures import compatible_scenario, diagnostic_outputs, prepare_operations
from agent.energyplus.taoyuan_controls import EVENT


class WholeRoofPVTest(TestCase):
    def test_registered_scope_and_disconnect_window(self):
        try:
            model = get_model("taoyuan_11a_b_l0", "taoyuan_20261217_031115")
        except ModelError as error:
            self.skipTest(f"Local registered model required: {error}")
        options = list(roof_pv.whole_building_options(model))
        self.assertEqual([row["parameter"]["value"] for row in options], [0.3, 0.5])
        selected = options[1]
        self.assertEqual(selected["target"]["count"], 29)
        self.assertTrue(compatible_scenario(selected, EVENT))
        self.assertFalse(compatible_scenario(selected, {**EVENT, "start_hour": 12}))
        self.assertFalse(compatible_scenario(selected, {**EVENT, "outage_hours": 48}))
        self.assertEqual(len(diagnostic_outputs(options, ["TZ_F05_B518"])), 30)
        ((measure, prepared),) = prepare_operations({"measure": selected}, model)
        self.assertEqual(measure.key, "roof_pv")
        self.assertEqual(len(prepared["members"]), 29)
        for field, replacement in (("members", prepared["members"][:-1]), ("inverter_efficiency", 1.0)):
            altered = deepcopy(selected)
            altered["target"][field] = replacement
            with self.assertRaises(ModelError):
                roof_pv.prepare(model, altered, legacy=False)

    def test_audit_sums_each_generator_once_and_checks_disconnect(self):
        item = {"target": {"scope": "whole_building", "inverter": "inv", "inverter_efficiency": 0.96,
                           "members": [{"generator": "east"}, {"generator": "west"}]}}
        proof = {"outputs": []}
        for key, variable in roof_pv.diagnostics(item):
            for window in ("outage", "recovery"):
                watts = 100
                if variable == roof_pv.AC:
                    watts = 0 if window == "outage" else 192
                proof["outputs"].append({"key": key, "variable": variable, "window": window, "status": "measured",
                                         "candidate": {"minimum": 0, "peak": watts, "time_integral_value_hours": watts}})
        result = roof_pv.audit_diagnostics(proof, item)
        self.assertEqual(result["outage_array_dc_kwh"], 0.2)
        self.assertEqual(result["outage_ac_kwh"], 0)
        self.assertFalse(result["inverter_island_supply"])
        with self.assertRaises(ModelError):
            roof_pv.audit_diagnostics({"outputs": proof["outputs"][1:]}, item)
        inconsistent = deepcopy(proof)
        inconsistent["outputs"][-1]["candidate"]["time_integral_value_hours"] = 150
        with self.assertRaises(ModelError):
            roof_pv.audit_diagnostics(inconsistent, item)
        proof["outputs"][-2]["candidate"]["peak"] = 1.0
        with self.assertRaises(ModelError):
            roof_pv.audit_diagnostics(proof, item)
