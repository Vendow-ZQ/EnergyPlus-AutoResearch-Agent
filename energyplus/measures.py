"""Domain registry for verified single-measure experiment models."""

from dataclasses import dataclass
from math import isfinite
from typing import Callable

from . import (
    balcony_shading, dorm_ventilation, glazing, natural_ventilation, reflective_roof, roof_insulation, roof_pv, timed_cooling, wall_insulation, window_shading,
)
from .building_scope import grouped
from .catalog import ModelError


@dataclass(frozen=True)
class Measure:
    key: str
    labels: tuple[str, str]
    options: Callable
    prepare: Callable
    apply: Callable
    verify: Callable
    describe: Callable
    legacy_key: str | None = None
    legacy_request: Callable | None = None
    legacy_receipt: Callable | None = None
    diagnostics: Callable | None = None
    diagnostic_windows: Callable | None = None
    missing_baseline: bool = False
    audit_diagnostics: Callable | None = None
    whole_building_options: Callable | None = None
    member_baseline: Callable | None = None


REGISTRY = {
    item.key: item for item in (
        Measure("window_glazing", ("外窗玻璃", "Window glazing"), glazing.study_options,
                glazing.prepare, glazing.apply, glazing.verify, glazing.describe, legacy_key="glazing",
                legacy_request=glazing.legacy_request, legacy_receipt=lambda receipt: receipt["windows"],
                diagnostics=glazing.diagnostics, whole_building_options=glazing.whole_building_options,
                member_baseline=glazing.member_baseline),
        Measure("roof_insulation", ("屋面保温", "Roof insulation"), roof_insulation.study_options,
                roof_insulation.prepare, roof_insulation.apply, roof_insulation.verify, roof_insulation.describe,
                "roof_insulation", roof_insulation.legacy_request, diagnostics=roof_insulation.diagnostics,
                whole_building_options=roof_insulation.whole_building_options,
                member_baseline=roof_insulation.member_baseline),
        Measure("wall_insulation", ("外墙保温", "Wall insulation"), wall_insulation.study_options,
                wall_insulation.prepare, wall_insulation.apply, wall_insulation.verify, wall_insulation.describe,
                diagnostics=wall_insulation.diagnostics, whole_building_options=wall_insulation.whole_building_options,
                member_baseline=wall_insulation.member_baseline),
        Measure("reflective_roof", ("高反射屋面", "Reflective roof"), reflective_roof.study_options,
                reflective_roof.prepare, reflective_roof.apply, reflective_roof.verify, reflective_roof.describe,
                diagnostics=reflective_roof.diagnostics, whole_building_options=reflective_roof.whole_building_options,
                member_baseline=reflective_roof.member_baseline),
        Measure("window_shading", ("外遮阳", "Exterior shading"), window_shading.study_options,
                window_shading.prepare, window_shading.apply, window_shading.verify, window_shading.describe,
                diagnostics=window_shading.diagnostics, whole_building_options=window_shading.whole_building_options,
                member_baseline=window_shading.member_baseline, audit_diagnostics=window_shading.audit_diagnostics),
        Measure("balcony_shading", ("阳台遮阳", "Balcony shading"), lambda model, windows, zones: (),
                balcony_shading.prepare, balcony_shading.apply, balcony_shading.verify, balcony_shading.describe,
                diagnostics=balcony_shading.diagnostics, whole_building_options=balcony_shading.whole_building_options,
                member_baseline=balcony_shading.member_baseline),
        Measure("natural_ventilation", ("可控自然通风", "Controlled natural ventilation"), natural_ventilation.study_options,
                natural_ventilation.prepare, natural_ventilation.apply, natural_ventilation.verify, natural_ventilation.describe,
                diagnostics=natural_ventilation.diagnostics, whole_building_options=dorm_ventilation.options,
                member_baseline=dorm_ventilation.member_baseline),
        Measure("precooling", ("预冷", "Precooling"), timed_cooling.precooling_options,
                timed_cooling.prepare, timed_cooling.apply, timed_cooling.verify, timed_cooling.describe,
                diagnostics=timed_cooling.diagnostics, diagnostic_windows=timed_cooling.diagnostic_windows,
                audit_diagnostics=timed_cooling.audit_diagnostics),
        Measure("recooling", ("复冷", "Post-outage cooling"), timed_cooling.recooling_options,
                timed_cooling.prepare, timed_cooling.apply, timed_cooling.verify, timed_cooling.describe,
                diagnostics=timed_cooling.diagnostics, diagnostic_windows=timed_cooling.diagnostic_windows,
                audit_diagnostics=timed_cooling.audit_diagnostics),
        Measure("roof_pv", ("并网屋面光伏", "Grid-tied roof PV"), roof_pv.study_options,
                roof_pv.prepare, roof_pv.apply, roof_pv.verify, roof_pv.describe, diagnostics=roof_pv.diagnostics,
                diagnostic_windows=roof_pv.diagnostic_windows, missing_baseline=True,
                audit_diagnostics=roof_pv.audit_diagnostics,
                whole_building_options=roof_pv.whole_building_options, member_baseline=roof_pv.member_baseline),
    )
}


def implementation(key: str) -> Measure:
    try:
        return REGISTRY[key]
    except (KeyError, TypeError) as error:
        raise ModelError("Unknown retrofit measure.") from error


def prepare_operations(values, baseline, *, frozen_option=None):
    """Resolve and validate against the frozen input before making a copy."""
    candidate = values.get("measure")
    legacy = [(item, values[item.legacy_key]) for item in REGISTRY.values()
              if item.legacy_key and values.get(item.legacy_key)]
    if candidate is not None:
        if legacy or values.get("source_edit") is not None or not isinstance(candidate, dict):
            raise ModelError("A structured measure must be submitted on its own.")
        measure = implementation(candidate.get("type"))
        parameter = candidate.get("parameter")
        value = parameter.get("value") if isinstance(parameter, dict) else None
        if type(value) not in (int, float) or not isfinite(value):
            raise ModelError("The measure must provide a finite numeric value with its unit.")
        whole_building = grouped(candidate)
        if whole_building:
            target = candidate["target"]
            if not isinstance(target.get("members"), list) or target.get("count") != len(target["members"]):
                raise ModelError("Whole-building candidate is missing its complete object inventory.")
            if measure.whole_building_options is None:
                raise ModelError("This measure has no approved whole-building scope.")
        evidence = {key: value for key, value in candidate.items() if key != "labels"}
        if frozen_option is not None:
            authorized = candidate == frozen_option
        else:
            options = measure.whole_building_options(baseline) if whole_building else measure.options(baseline, None, None)
            authorized = any(option == evidence for option in options)
        if not authorized:
            raise ModelError("The target or parameter differs from the verified registered measure options.")
        return [(measure, measure.prepare(baseline, candidate, legacy=False))]
    if len(legacy) > 1 or any(item.key != "window_glazing" for item, _ in legacy) and values.get("source_edit"):
        raise ModelError("Submit just one registered measure.")
    return [(measure, measure.prepare(baseline, value, legacy=True)) for measure, value in legacy]


def diagnostic_outputs(options, zones):
    keys = set()
    # Exterior solar gains reach bedrooms through their unconditioned balconies.
    witnesses = set(zones) | {zone + "_Balcony" for zone in zones}
    for option in options:
        measure = implementation(option["type"])
        if measure.diagnostics:
            target = option["target"]
            members = target.get("members", [target])
            names = {row.get("diagnostic_key", row["name"]).casefold() for row in members
                     if row.get("zone") in witnesses}
            if measure.key == "natural_ventilation" and "strategy" in option["parameter"]:
                from .door_controls import diagnostics
                selected = [r for r in members if r["zone"] in witnesses or r["balcony"] in witnesses]
                keys.update(diagnostics(selected or members[:1]))
            elif measure.key == "window_shading" and "shade" in option["parameter"]:
                if not names:
                    names.add(members[0]["name"].casefold())
                keys.update(pair for pair in measure.diagnostics(option) if pair[0].casefold() in names)
            elif grouped(option) and measure.key == "roof_pv":
                keys.update(measure.diagnostics(option))
            elif grouped(option) and "board" in option.get("parameter", {}) and not names:
                # If scoring zones have no directly linked surface, retain one separate physical witness.
                keys.add(min(measure.diagnostics(option)))
            elif grouped(option):
                keys.update(pair for pair in measure.diagnostics(option) if pair[0].casefold() in names)
            elif names:
                keys.update(measure.diagnostics(option))
    return [list(key) for key in sorted(keys)]


def compatible_scenario(item, scenario):
    required = item["target"].get("required_scenario", {})
    return all(required[key] == scenario.get(key, 24 if key == "outage_hours" else None) for key in required)
