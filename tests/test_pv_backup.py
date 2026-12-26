from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from agent.energyplus.catalog import ModelError
from agent.energyplus.pv_backup import Battery, dispatch, outage_supply
from agent.energyplus.roof_pv import AC, DC


class BackupTest(TestCase):
    def setUp(self):
        self.settings = dict(mode="island", interval_minutes=30, inverter_kw=2,
                             inverter_efficiency=0.8, critical_kw=1)
        self.battery = Battery(capacity_kwh=2, initial_kwh=1.8, reserve_kwh=0.5,
                               charge_kw=1, discharge_kw=0.75, charge_efficiency=0.8,
                               discharge_efficiency=0.9)

    def test_grid_only_disconnect_and_inverter_limit(self):
        self.settings["mode"] = "grid_only"
        grid = dispatch([5, 0], **self.settings)
        self.assertEqual(grid["totals"]["served_kwh"], 0)
        self.settings["mode"] = "island"
        island = dispatch([5, 0], **self.settings)["totals"]
        self.assertEqual(island["available_ac_kwh"], 1)
        self.assertEqual(island["curtailed_ac_kwh"], 0.5)
        self.assertEqual(island["served_kwh"], 0.5)
        self.assertEqual(island["hours_before_first_shortfall"], 0.5)

    def test_conservation_with_charging_and_shortfall(self):
        self.settings.update(critical_kw=[0, 0, 1, 1, 1, 1, 1])
        result = dispatch([5, 3, 0, 0, 0, 0, 0], battery=self.battery, **self.settings)
        self.assertAlmostEqual(result["steps"][0]["end_kwh"], 2)
        self.assertAlmostEqual(result["steps"][2]["discharge_kw"], 0.75)
        self.assertAlmostEqual(result["totals"]["end_kwh"], 0.5)
        self.assertAlmostEqual(result["totals"]["hours_before_first_shortfall"], 1)
        for step in result["steps"]:
            self.assertAlmostEqual(step["demand_kw"], step["served_kw"] + step["unmet_kw"])
            self.assertAlmostEqual(step["available_ac_kw"] + step["discharge_kw"],
                                   step["served_kw"] + step["charge_kw"] + step["curtailed_ac_kw"])
        totals = result["totals"]
        self.assertAlmostEqual(totals["end_kwh"], 1.8 + 0.8 * totals["charge_kwh"] - totals["discharge_kwh"] / 0.9)

    def test_storage_power_limit_and_recharge_after_shortfall(self):
        settings = self.settings | {"critical_kw": [1, 0, 1], "interval_minutes": 60}
        battery = Battery(4, 1, 1, 0.5, 1, 0.9, 0.9)
        result = dispatch([0, 5, 0], battery=battery, **settings)
        empty, sunny, dark = result["steps"]
        self.assertEqual(empty["served_kw"], 0)
        self.assertAlmostEqual(sunny["charge_kw"], 0.5)
        self.assertAlmostEqual(sunny["curtailed_ac_kw"], 1.5)
        self.assertAlmostEqual(dark["served_kw"], 0.405)
        self.assertAlmostEqual(dark["end_kwh"], 1)
        self.assertEqual(result["totals"]["hours_before_first_shortfall"], 0)

    def test_invalid_inputs(self):
        for change in [dict(critical_kw=[1]), dict(critical_kw=-1), dict(critical_kw=float("nan")),
                       dict(mode="grid_only", battery=self.battery), dict(mode="auto"),
                       dict(interval_minutes=0), dict(inverter_efficiency=1.1)]:
            with self.subTest(change=change), self.assertRaises(ModelError):
                dispatch([1, 1], **(self.settings | change))
        with self.assertRaises(ModelError):
            Battery(2, 0, 1, 1, 1, 1, 1)


class OutageSupplyTest(TestCase):
    def test_two_arrays_and_rejection_of_active_inverter(self):
        start = datetime(2026, 8, 9)
        times = [start, start + timedelta(hours=1)]
        run = SimpleNamespace(
            scenario="outage", role="candidate", reference={},
            state={"artifact_sha256": {"in.idf": "idf", "eplusout.sql": "sql"}},
            audit={"grid_schedule_verified": True, "event_max_facility_electricity_j_per_interval": 0,
                   "interval_minutes": 60},
            outage_window=lambda: (start, start + timedelta(hours=2), None),
            artifact_paths=lambda: (Path("eplusout.sql"), Path("in.idf")),
        )
        equipment = [{"name": name, "type": "Generator:Photovoltaic"} for name in ("A", "B")]
        equipment.append({"name": "C", "type": "ElectricLoadCenter:Inverter:Simple"})
        series = {(DC, "A", "W"): (times, [200, 300], 60),
                  (DC, "B", "W"): (times, [700, 800], 60),
                  (AC, "C", "W"): (times, [0, 0], 60)}
        config = dict(mode="island", inverter_kw=2, inverter_efficiency=1, critical_kw=1)
        with (patch("agent.energyplus.pv_backup.load_simulation_result", return_value=run),
              patch("agent.energyplus.pv_backup.fingerprint", side_effect=lambda path: path.suffix[1:]),
              patch("agent.energyplus.pv_backup.read_input", return_value={"objects": equipment}),
              patch("agent.energyplus.pv_backup.open_outputs"),
              patch("agent.energyplus.pv_backup.output_series_many", return_value=series) as read):
            result = outage_supply("example", config)
            self.assertEqual(set(read.call_args.args[1]), set(series))
            self.assertEqual(result["arrays"], 2)
            self.assertAlmostEqual(result["totals"]["pv_dc_kwh"], 2)
            self.assertAlmostEqual(result["totals"]["served_kwh"], 1.9)
            series[AC, "C", "W"][1][0] = 100
            with self.assertRaisesRegex(ModelError, "zero AC"):
                outage_supply("example", config)
            run.state["artifact_sha256"]["in.idf"] = "changed"
            with self.assertRaisesRegex(ModelError, "hash"):
                outage_supply("example", config)
