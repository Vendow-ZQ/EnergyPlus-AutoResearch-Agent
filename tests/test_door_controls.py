"""Door policies, matched flow evidence and R6 tool authorization."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from unittest import TestCase

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.door_controls import catalog, prepare, TEMP, HUMIDITY, MIXING, HEAT, FRACTION
from agent.energyplus.measures import compatible_scenario, diagnostic_outputs, prepare_operations
from agent.metrics.door_verification import decision, audit_series
from agent.research.design_space import discover
from agent.tools.registry import execute_tool


class DoorTest(TestCase):
    def test_decisions(self):
        start = datetime(2026,8,9)
        rules = catalog()
        self.assertEqual(len(rules), 8)
        for key, rule in rules.items():
            for hour in (0,7,8,19,20,23):
                stamp = start.replace(hour=hour)
                opened = decision(rule, stamp, 30, 28, .018, .015)
                self.assertEqual(opened, rule["control"] != "closed" and rule.get("delta_c") != 2
                                 and (rule["control"] != "night" or hour < 8 or hour >= 20))
                if rule["control"] in ("temperature", "enthalpy", "temperature_humidity"):
                    self.assertFalse(decision(rule, stamp, 30, 30, .016, .016))
        for key in ("enthalpy", "cool-dry"):
            self.assertFalse(decision(rules["door-v1-"+key],start,30,29,.012,.022))

    def test_replay(self):
        epoch = datetime(2026,8,9)
        times = [epoch + timedelta(minutes=m) for m in range(4)]
        rooms = [dict(zone="Z",balcony="B",base_m3_s=.01,extra_m3_s=.04)]
        before = {(FRACTION,"Schedule Value"):[1]*4}
        for key in ("Z","B"):
            before[key,MIXING] = [.01]*4
            before[key,HUMIDITY] = [.016]*4
            before[key,TEMP] = [30]*4
        for name in HEAT:
            before["Z",name] = [0]*4
        after = deepcopy(before)
        after["B",TEMP] = [29,31,29,29]
        for key in ("Z","B"):
            after[key,MIXING][1] = .05
        def check():
            return audit_series(times,1,before,after,rooms,catalog()["door-v1-cooler"],times[1],times[3])
        self.assertEqual(check()["rooms"]["Z"]["switches"],1)
        for key,i in ((("Z",MIXING),1),(("B",MIXING),3),((FRACTION,"Schedule Value"),2)):
            saved = after[key][i]
            after[key][i] = 0
            with self.assertRaises(ModelError):
                check()
            after[key][i] = saved

    def test_r6_tool(self):
        args = dict(model_id="taoyuan_11a_b_l0", revision="taoyuan_20261227_r6",
                    outage_date="2026-08-10", start_hour=12, outage_hours=48)
        try:
            model = get_model(args["model_id"],args["revision"])
        except ModelError:
            self.skipTest("Requires registered R6")
        result = execute_tool("list_ventilation_strategies",json.dumps(args))
        self.assertEqual({r["option_id"] for r in result["choices"]},set(catalog()))
        self.assertEqual(result["target"]["exterior_open_fraction"],.5)
        self.assertNotIn("members", result["target"])
        for bad in (dict(start_hour=8),dict(outage_hours=8),dict(exterior_open_fraction=1),dict(outage_date="2026-09-05")):
            self.assertIn("error",execute_tool("list_ventilation_strategies",json.dumps(dict(args,**bad))))
        items,_ = discover(model,dict(args,scenario="outage"),only="natural_ventilation")
        for item in items:
            for hours in (24,48,72,168):
                for hour in (0,12):
                    self.assertTrue(compatible_scenario(item,dict(scenario="outage",start_hour=hour,outage_hours=hours)))
            self.assertFalse(compatible_scenario(item,dict(scenario="annual")))
            req = prepare(item)
            self.assertEqual(len(req["programs"]),130)
            self.assertEqual(len(set(req["actuators"].values())),260)
            self.assertTrue(all(name.endswith(("_1_0","_1_1")) for name in req["actuators"].values()))
        z = "TZ_F05_B518"
        outputs = diagnostic_outputs(items,[z])
        self.assertIn([z+"_Balcony",HUMIDITY],outputs)
        self.assertEqual(len(outputs),11)
        altered = deepcopy(items[-1])
        altered["target"]["members"][0]["extra_m3_s"] = 500
        with self.assertRaises(ModelError):
            prepare_operations({"measure":altered},model)
