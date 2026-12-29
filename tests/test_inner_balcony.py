"""Checks for the local calibrated Taoyuan workflow and policy semantics."""
from copy import deepcopy
from unittest import TestCase

from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.inner_balcony import APERTURE, OVERLAP, POLICIES, prepare, MIXING
from agent.energyplus.glazing import product_id, representative_glazing
from agent.energyplus.measures import diagnostic_outputs, prepare_operations
from agent.energyplus.taoyuan_controls import EVENT
from agent.research.design_space import discover
from agent.research.physics_matrix import build
from agent.research.retrofit_options import planner_options, strategy_label


class InnerBalconyTest(TestCase):
    def test_screen_extends_only_default_balcony_warmup_cap(self):
        raw = "Timestep,\n  60;\nBuilding,\n  B,\n  ,  !- Maximum Number of Warmup Days\n  ;\n"
        model = {"Timestep": {"T": dict(number_of_timesteps_per_hour=60)}, "Building": {"B": {}},
                 "Construction": {APERTURE: {}}}
        text, screened = build(raw, model, [], 10)
        self.assertIn("100,  !- Maximum Number of Warmup Days", text)
        self.assertEqual(screened["Building"]["B"], {"maximum_number_of_warmup_days": 100})
        self.assertEqual(build(raw, model, [], 1), (raw, model))
        with self.assertRaises(ModelError):
            build(raw.replace("!-", "!"), model, [], 10)
        model["Building"]["B"]["maximum_number_of_warmup_days"] = 50
        explicit = raw.replace(",  !-", "50,  !-")
        self.assertEqual(build(explicit, model, [], 10)[0], explicit.replace("60;", "6;"))
        model["Construction"] = {}
        model["Building"]["B"].clear()
        self.assertEqual(build(raw, model, [], 10)[0], raw.replace("60;", "6;"))

    def test_native_glazing_excludes_openings_and_preserves_original_materials(self):
        old = {"Aperture_A": APERTURE, "OverlapLeft_A": OVERLAP, "OverlapRight_A": OVERLAP, "W": "C"}
        windows = {n: dict(surface_type="Window", building_surface_name="Wall", construction_name=c)
                   for n, c in old.items()}
        model = {"BuildingSurface:Detailed": {"Wall": dict(outside_boundary_condition="Outdoors", zone_name="Z")},
                 "FenestrationSurface:Detailed": windows,
                 "Construction": {"C": dict(outside_layer="G"),
                                  OVERLAP: dict(outside_layer="Pane", layer_2="Gap", layer_3="Pane")},
                 "WindowMaterial:Glazing": {"Pane": {}}, "WindowMaterial:Gas": {"Gap": {}},
                 "WindowMaterial:SimpleGlazingSystem": {"G": dict(u_factor=4, solar_heat_gain_coefficient=.5,
                                                                  visible_transmittance=.6)}}
        raw = "".join(f"FenestrationSurface:Detailed,\n  {n},\n  Window,\n  {c},\n  Wall;\n" for n, c in old.items())
        members = [dict(name=side+"_A", zone="Z", assembly=side) for side in ("OverlapLeft", "OverlapRight")]
        members.append(dict(name="W", zone="Z", glazing=dict(u_factor=4, shgc=.5, visible_transmittance=.6)))
        product = representative_glazing()[0]
        option = dict(type="window_glazing", id=product_id(product),
                      parameter=dict(baseline=None, value=product["shgc"], product=product),
                      target=dict(scope="whole_building", members=members, count=3))
        before = deepcopy(model)
        text, after = build(raw, model, [option], 1)
        self.assertEqual(model, before)
        self.assertIn(f"Aperture_A,\n  Window,\n  {APERTURE},", text)
        bound = after["FenestrationSurface:Detailed"]
        self.assertEqual(bound["Aperture_A"], windows["Aperture_A"])
        self.assertEqual(after["WindowMaterial:SimpleGlazingSystem"]["G"], model["WindowMaterial:SimpleGlazingSystem"]["G"])
        self.assertEqual({n for n in windows if bound[n] != windows[n]}, {m["name"] for m in members})
        for change in (dict(name="Aperture_A"), dict(assembly="OverlapRight"), dict(zone="Other")):
            bad = deepcopy(option)
            bad["target"]["members"][0].update(change)
            with self.assertRaises(ModelError):
                build(raw, model, [bad], 1)
        with self.assertRaises(ModelError):
            build(raw.replace("OverlapLeft_A", "Unknown"), model, [option], 1)
        with self.assertRaises(ModelError):
            build(raw, model, [option, option], 1)
        members[-1]["glazing"]["shgc"] = .21
        with self.assertRaises(ModelError):
            build(raw, model, [option], 1)

    def test_policies_only_override_glass_door(self):
        for number, state in enumerate(("0", "((CurrentTime <= 8) || (CurrentTime > 20))", "1")):
            item = {"parameter": {"value": number}, "target": {"members": []}}
            request = prepare(item)
            self.assertEqual(request["schedule"], "Dorm Inner Door Open AC Off")
            self.assertEqual(request["lines"], [
                "IF (Month == 8) && (DayOfMonth == 9)", "SET InnerDoorOverride = " + state,
                "ELSE", "SET InnerDoorOverride = Null", "ENDIF"])

    def test_calibrated_workflow(self):
        for revision in ("taoyuan_20261227_r5", "taoyuan_20261227_r5_low_plugs"):
            try:
                model = get_model("taoyuan_11a_b_l0", revision)
                break
            except ModelError:
                continue
        else:
            self.skipTest("Requires a registered local R5 workflow")
        options, capabilities = discover(model, EVENT)
        groups = {item["type"]: item for item in options}
        self.assertEqual({key: item["target"]["count"] for key, item in groups.items()},
                         dict(window_glazing=271, window_shading=401, roof_insulation=49,
                              wall_insulation=218, reflective_roof=49, natural_ventilation=130))
        self.assertEqual({row["type"] for row in capabilities if row["enabled"]}, set(groups))
        glazing = groups["window_glazing"]
        names = {r["name"] for r in glazing["target"]["members"]}
        self.assertFalse(any(n.startswith(("Aperture_", "GlassDoor_")) for n in names))
        self.assertEqual(sum(n.startswith("Overlap") for n in names), 260)
        ventilation = groups["natural_ventilation"]
        self.assertIn(POLICIES[2], strategy_label(ventilation))
        self.assertEqual(len({o["id"] for o in options}), len(options))
        self.assertEqual({o["parameter"]["policy"] for o in options if o["type"] == "natural_ventilation"},
                         set(POLICIES.values()))
        zone = "TZ_F05_B518"
        diagnostics = diagnostic_outputs(options, [zone])
        self.assertIn([zone, MIXING], diagnostics)
        self.assertIn(["OverlapLeft_F05_B518", "Surface Window Transmitted Solar Radiation Rate"], diagnostics)
        self.assertEqual(len(planner_options(options, [zone])), 6)
        for item in groups.values():
            prepare_operations({"measure": item}, model)
        bad = deepcopy(ventilation)
        bad["target"]["members"][0]["name"] = "AlwaysOpen_F05_B518"
        with self.assertRaises(ModelError):
            prepare_operations({"measure": bad}, model)
        other, _ = discover(model, dict(EVENT, start_hour=12))
        self.assertFalse(any(o["type"] == "natural_ventilation" for o in other))
