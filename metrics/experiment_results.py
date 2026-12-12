"""Persist metrics and compare matching baseline and retrofit scenario results."""

import json
from datetime import UTC, datetime
from importlib.metadata import version

from ..energyplus.catalog import ModelError, read_json
from ..energyplus.provenance import control_signatures
from ..energyplus.run_results import SimulationResult, load_simulation_result, read_evidence_record
from ..energyplus.inspection import read_input
from ..workspace import atomic_text, display_path, fingerprint
from .annual import annual_metrics
from .energyplus_sql import available_outputs, open_outputs
from .resilience import SET_PERSON, THRESHOLDS, score_resilience
from .zone_temperature import zone_temperature_metrics


def annual_method(values: dict, zones: list[str]) -> dict:
    method = values.copy()
    if ("threshold_c" in method) != ("threshold_basis" in method):
        raise ModelError("Provide both the occupied overheating threshold and its basis.")
    if "bedroom_zones" in method:
        method["bedroom_zones"] = sorted({zone.upper() for zone in method["bedroom_zones"]})
        if set(method["bedroom_zones"]) - set(zones):
            raise ModelError("Bedroom zones must be included when submitting the annual simulation.")
        if method.get("night_start_hour", 22) == method.get("night_end_hour", 7):
            raise ModelError("The nighttime window must have distinct start and end hours.")
    if "cooling_sources" in method:
        sources = method["cooling_sources"]
        if len({source["key"].casefold() for source in sources}) != len(sources) or any(
            source["weight"] <= 0 for source in sources
        ):
            raise ModelError("Cooling output keys must be unique with positive representation weights.")
        if "cooling_scope" not in method:
            raise ModelError("Specify which cooling demand is represented and how coverage and weights were established.")
        method["cooling_sources"] = sorted(sources, key=lambda item: item["key"].casefold())
    if "conditioned_area_m2" in method and (method["conditioned_area_m2"] <= 0 or "conditioned_area_basis" not in method):
        raise ModelError("A conditioned-area override needs a positive area and its documented basis.")
    if "hvac_meters" in method:
        meters = method["hvac_meters"]
        if "hvac_scope" not in method or len({meter.casefold() for meter in meters}) != len(meters) or any(
            meter.casefold() == "electricity:facility" for meter in meters
        ):
            raise ModelError("Provide non-overlapping HVAC meters and their scope. Exclude the facility-total meter.")
        method["hvac_meters"] = sorted(meters, key=str.casefold)
    return method


def stored_metrics(run: SimulationResult, metrics_id: str) -> tuple[dict, str]:
    path = run.evidence_path("metrics", metrics_id)
    if not path.is_file():
        raise ModelError("No saved metrics with that ID. Use action=compute.")
    location = display_path(path)
    return read_evidence_record(location, "metrics"), location


def artifact_hashes(run: SimulationResult, sql, idf) -> dict:
    hashes = {"sql": fingerprint(sql), "idf": fingerprint(idf)}
    recorded = run.state.get("artifact_sha256", {})
    if any(recorded.get(name, hashes[key]) != hashes[key] for key, name in (("sql", "eplusout.sql"), ("idf", "in.idf"))):
        raise ModelError("The solver artifacts changed after the run completed.")
    if run.expected_idf_sha256 and run.expected_idf_sha256 != hashes["idf"]:
        raise ModelError("The solver input differs from the checked paired-run artifact.")
    return hashes


def metric_profile(run: SimulationResult, values: dict) -> str:
    profile = values.get("metric_profile")
    if profile is None:
        if "annual" in values or run.scenario == "annual":
            profile = "annual"
        elif "temperature" in values:
            profile = "temperature"
        elif run.scenario in {"outage", "normal_control"}:
            profile = "resilience"
        elif run.source == "paired" and run.zones:
            profile = "temperature"
        else:
            raise ModelError("Choose metric_profile=annual or temperature, or use action=outputs to inspect the SQL.")
    if any(option in values and option != profile for option in ("annual", "temperature")):
        raise ModelError("Metric options must match the selected metric_profile.")
    if "resilience_index" in values and profile != "resilience":
        raise ModelError("resilience_index requires the resilience metric profile.")
    return profile


def measurement_setup(run: SimulationResult, profile: str, values: dict) -> tuple[dict, list[str]]:
    zones = run.zones
    if profile == "annual":
        if run.scenario in {"outage", "normal_control"}:
            raise ModelError("Annual metrics require a separate full-year normal-power run.")
        options = values.get("annual", {})
        selected = sorted({name.upper() for name in options.get("zones", [])})
        if zones and set(selected) - set(zones):
            raise ModelError("Requested occupied zones must have been included in the annual run.")
        zones = selected or zones or sorted({name.upper() for name in options.get("bedroom_zones", [])})
        return annual_method({key: value for key, value in options.items() if key != "zones"}, zones), zones
    if profile == "temperature":
        options = values.get("temperature", {})
        zone = options.get("zone") or (zones[0] if len(zones) == 1 else None)
        if not zone:
            raise ModelError("Provide the exact thermal-zone key in temperature.zone.")
        threshold = options.get("threshold_c", run.settings.get("temperature_threshold_c"))
        if threshold is None:
            threshold = 28.0
        return {"zone": zone.upper(), "threshold_c": threshold}, [zone.upper()]
    if run.scenario not in {"outage", "normal_control"}:
        raise ModelError("HI/SET requires an audited outage or matched-control scenario with event dates.")
    index = values.get("resilience_index")
    if "resilience_index" in values and index not in ("HI", "SET"):
        raise ModelError("Select HI or SET for resilience_index.")
    method = {"thresholds_c": {index: THRESHOLDS[index]} if index else THRESHOLDS,
              "interval_minutes": 10, "recovery_hold_minutes": 60}
    if index == "HI":
        return method, zones
    try:
        set_version = version("pythermalcomfort")
    except ImportError as error:
        raise ModelError("Install pythermalcomfort from agent/requirements.txt before calculating SET.") from error
    return {**method, "set_person": SET_PERSON, "set_version": set_version}, zones


def compute_experiment_metrics(values: dict) -> dict:
    action = values["action"]
    run = load_simulation_result(values)
    if action == "outputs":
        sql, _ = run.artifact_paths()
        return {**available_outputs(sql, values), "run": run.reference}
    if any(key in values for key in ("output_contains", "limit", "offset")):
        raise ModelError("Output filters apply only to action=outputs.")
    metrics_id = values.get("metrics_id", "metrics")
    if action == "get":
        record, location = stored_metrics(run, metrics_id)
        return {"record": record, "metrics_record": location}

    sql, idf = run.artifact_paths()
    profile = metric_profile(run, values)
    method, zones = measurement_setup(run, profile, values)
    window = run.outage_window() if profile == "resilience" else None
    hashes = artifact_hashes(run, sql, idf)
    path = run.evidence_path("metrics", metrics_id)
    if path.is_file():
        return existing_metrics(path, profile, method, hashes)
    conditions = run.comparison_settings
    if profile == "temperature":
        metrics, conditions["temperature_axis_sha256"] = zone_temperature_metrics(
            sql, method["zone"], method["threshold_c"],
        )
    else:
        with open_outputs(sql) as connection:
            if profile == "annual":
                metrics = annual_metrics(connection, zones, method)
                conditions["annual_window"] = metrics["calendar"]
            else:
                metrics = score_resilience(connection, zones, *window, run.scenario,
                                           index=values.get("resilience_index"))
    if zones != run.zones:
        conditions["zones"] = zones
    solver = read_input(idf)
    conditions.update(energyplus_version=solver["version"], solver_configuration=control_signatures(solver["objects"]))
    record = {"version": 1, "metrics_id": metrics_id, "candidate_id": run.candidate_id, "run_id": run.run_id,
              "run": run.reference, "case": run.role, "scenario": run.scenario, "metric_profile": profile,
              "baseline": run.baseline, "baseline_sha256": run.baseline_sha256, "model_sha256": run.model_sha256,
              "plan": run.plan, "measure_numbers": run.measure_numbers, "created_at": datetime.now(UTC).isoformat(),
              "hashes": hashes, "simulation_result": display_path(run.case_folder / "result.json"),
              "audit": run.audit, "conditions": conditions, "method": method, "metrics": metrics}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        atomic_text(path, json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n", overwrite=False)
    except FileExistsError:
        return existing_metrics(path, profile, method, hashes)
    return metrics_receipt(record, path, "computed")


def record_profile(record: dict) -> str:
    return record.get("metric_profile", "annual" if record["scenario"] == "annual" else "resilience")


def metrics_receipt(record, path, status: str) -> dict:
    return {"status": status, "scenario": record["scenario"], "metrics_id": record["metrics_id"],
            "metric_profile": record_profile(record), "metrics": record["metrics"], "metrics_record": display_path(path)}


def existing_metrics(path, profile: str, method: dict, hashes: dict) -> dict:
    record = read_json(path)
    if record_profile(record) != profile or record["method"] != method or record["hashes"] != hashes:
        raise ModelError("The metric profile, method or simulation outputs differ. Use a new metrics_id.")
    return metrics_receipt(record, path, "already_computed")
