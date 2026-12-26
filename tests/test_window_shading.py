from unittest import TestCase

from agent.energyplus.measures import implementation
from agent.energyplus.window_shading import VARIABLES


class WindowShadingTest(TestCase):
    def test_no_direct_response_is_distinct_from_missing_or_reduced_exposure(self):
        item = {"target": {"members": [{"name": name} for name in ("still", "missing", "shaded")]}}
        rows = [{"key": key, "variable": variable, "status": "measured",
                 "baseline": {"mean": 0.5}, "candidate": {"mean": 0.5 - change},
                 "changed_hours": int(change > 0)}
                for key, change in (("STILL", 0), ("shaded", 0.25)) for variable in VARIABLES]
        rows.append({"key": "missing", "variable": VARIABLES[0], "status": "unavailable"})
        audit = implementation("window_shading").audit_diagnostics({"outputs": rows}, item)
        self.assertEqual((audit["target_count"], audit["measured_count"]), (3, 2))
        self.assertNotIn("missing", audit["windows"])
        self.assertFalse(audit["windows"]["still"]["direct_response_observed"])
        self.assertTrue(audit["windows"]["shaded"]["direct_response_observed"])
        self.assertEqual(audit["windows"]["shaded"]["transmitted_solar_delta_w"], -0.25)
