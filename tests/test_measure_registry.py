from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.energyplus.catalog import ModelError, get_model
from agent.energyplus.measure_options import candidate
from agent.energyplus.measures import REGISTRY, Measure, compatible_scenario, prepare_operations
from agent.energyplus.phase_change_material import phase_change_idf, validate_material, verify_phase_change
from agent.tests.integration.verify_pcm_mechanism import MATERIAL, TARGET, cell
from agent.tests.integration.verify_taoyuan_roof import MODEL
from agent.energyplus.taoyuan_controls import EVENT


class MeasureRegistryTest(TestCase):
    def test_each_registered_measure_checks_parameters_and_objects(self):
        try:
            taoyuan = get_model(**MODEL)
        except ModelError as error:
            self.skipTest(f"Local Taoyuan model registration required: {error}")
        zone = ["TZ_F05_B518"]
        for kind, implementation in REGISTRY.items():
            with self.subTest(measure=kind):
                if kind == "balcony_shading":
                    continue  # The complete balcony inventory is verified with the Liyuan model.
                options = list(implementation.options(taoyuan, None, zone))
                self.assertTrue(options)
                item = options[0]
                ((actual, prepared),) = prepare_operations({"measure": item}, taoyuan)
                self.assertIs(actual, implementation)
                self.assertIsNotNone(prepared)
                self.assertEqual(list(implementation.options(taoyuan, None, ["UNKNOWN_ZONE"])), [])
                for key, value in [("value", 99999), ("value", False), ("unit", "incorrect")]:
                    altered = deepcopy(item)
                    altered["parameter"][key] = value
                    with self.assertRaises(ModelError):
                        prepare_operations({"measure": altered}, taoyuan)
                altered = deepcopy(item)
                altered["target"]["object_id"] = "unrelated-model-object"
                with self.assertRaises(ModelError):
                    prepare_operations({"measure": altered}, taoyuan)
                if item["target"].get("required_scenario"):
                    self.assertTrue(compatible_scenario(item, EVENT))
                    self.assertFalse(compatible_scenario(item, {**EVENT, "start_hour": 12}))
                    self.assertFalse(compatible_scenario(item, {"scenario": "annual"}))

    def test_pcm_requires_positive_properties_and_monotonic_finite_data(self):
        self.assertEqual(validate_material(MATERIAL), MATERIAL)
        for changes in [{"thickness_m": 0}, {"conductivity_w_mk": float("inf")},
                        {"temperature_enthalpy": [[10, 0], [10, 30], [30, 100]]},
                        {"temperature_enthalpy": [[10, 0], [20, -30], [30, 100]]}]:
            with self.assertRaises(ModelError):
                validate_material({**MATERIAL, **changes})


    def test_new_registry_entry_dispatches_without_a_new_builder_branch(self):
        baseline = object()
        item = candidate("fixture_measure", {"object_id": "fixture"}, "fraction", 0.5, 0.0, "1")
        prepare = Mock(return_value="prepared")
        entry = Measure("fixture_measure", ("测试", "Test"),
                        lambda model, windows, zones: [item], prepare, Mock(), Mock(), Mock())
        with patch.dict(REGISTRY, {entry.key: entry}):
            self.assertEqual(prepare_operations({"measure": item}, baseline), [(entry, "prepared")])
        prepare.assert_called_once_with(baseline, item, legacy=False)

    def test_pcm_readback_rejects_an_unrelated_surface(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "cell.idf"
            source.write_text(cell() + phase_change_idf(MATERIAL))
            self.assertEqual(verify_phase_change(source, MATERIAL, TARGET)["algorithm"], "CondFD")
            with self.assertRaises(ModelError):
                verify_phase_change(source, MATERIAL, "Unregistered wall")
