"""Submit isolated EnergyPlus outage, normal-control and annual simulations."""

import calendar
import csv
import json
import re
import shutil
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from ..events import EXPERIMENT_SUBMITTED
from .openstudio import resolve_openstudio
from ..experiment_hooks import wake_experiment_listeners
from ..metrics.energyplus_sql import full_year, open_outputs, output_series, output_series_many
from ..workspace import atomic_text, candidate_lock, candidate_path, display_path, fingerprint, tree_digest
from .candidates import copy_model_tree, create_model_candidate, open_candidate
from .catalog import ModelError, get_model, read_json
from .inspection import read_input
from .run_results import ANNUAL_TIMESTEPS_PER_HOUR, DEFAULT_OUTAGE_HOURS, OUTAGE_LENGTHS, outage_window
from .run_state import experiment_folder, experiment_status
from .simulation import finish_run, launch_worker, resolve_workflow_inputs, wait_for_worker


MEASURE = Path(__file__).with_name("configure_outage")
DURATION_MEASURE = MEASURE.with_name("configure_outage_duration")
DIAGNOSTIC_MEASURE = Path(__file__).with_name("diagnostic_measure")
ANNUAL_TIMESTEP_MEASURE = Path(__file__).with_name("annual_timestep")
ACTIVE = {"preparing", "queued", "running"}
THERMAL_OUTPUTS = ("Zone Other Equipment Convective Heating Rate", "Zone Other Equipment Latent Gain Rate")
LEAD_IN_DAYS = 14


def annual_weather(path: Path) -> int:
    # Typical-year EPWs can use different historical years for different months.
    with path.open(encoding="utf-8-sig") as stream:
        rows = csv.reader(stream)
        headers = [next(rows, []) for _ in range(8)]
        periods = headers[-1]
        bounds = ["".join(part.split()) for part in periods[-2:]]
        if len(periods) != 7 or periods[:2] != ["DATA PERIODS", "1"] or bounds != ["1/1", "12/31"]:
            raise ModelError("Annual simulation requires a registered EPW covering January 1 through December 31.")
        if periods[2].strip() != "1":
            raise ModelError("Annual simulation uses a 60-minute timestep and requires an hourly EPW.")
        stamps = []
        for row in rows:
            if len(row) < 10:
                raise ModelError("Incomplete annual EPW weather record.")
            try:
                stamps.append(tuple(int(value) for value in row[1:5]))
                dry, humidity = float(row[6]), float(row[8])
            except ValueError as error:
                raise ModelError("Invalid annual EPW weather record.") from error
            if not -90 <= dry <= 70 or not 0 <= humidity <= 100:
                raise ModelError("Annual EPW contains missing or invalid dry-bulb temperature or humidity.")
    year = 2000 if any(stamp[:2] == (2, 29) for stamp in stamps) else 2001
    index = 0
    day = date(year, 1, 1)
    while day.year == year:
        for hour in range(1, 25):
            # Hourly files can use start, midpoint or end labels within the hour.
            if (index >= len(stamps) or stamps[index][:3] != (day.month, day.day, hour)
                    or not 0 <= stamps[index][3] <= 60):
                raise ModelError("Gaps or duplicate records in the annual EPW.")
            index += 1
        day += timedelta(days=1)
    if index != (365 + calendar.isleap(year)) * 24 or index != len(stamps):
        raise ModelError("The EPW does not contain exactly one full weather year.")
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    if (weekday := periods[4].strip().casefold()) not in weekdays:
        raise ModelError("The annual EPW has no valid first weekday.")
    return next(candidate for candidate in range(2000, 2028)
                if calendar.isleap(candidate) == calendar.isleap(year)
                and date(candidate, 1, 1).weekday() == weekdays.index(weekday))


def adapter_digest(directory: Path, hours: int, annual_timestep: Path | None = None) -> str:
    original = tree_digest(directory / MEASURE.name)
    if annual_timestep is not None:
        return sha256(f"{original}:{tree_digest(annual_timestep)}".encode()).hexdigest()
    if hours == DEFAULT_OUTAGE_HOURS:
        return original
    extended = tree_digest(directory / DURATION_MEASURE.name)
    return sha256(f"{original}:{extended}".encode()).hexdigest()


def configure_scenario(workflow: Path, folder: Path, spec: dict) -> None:
    hours = spec.get("outage_hours", DEFAULT_OUTAGE_HOURS)
    adapter_root = folder / "scenario_measures"
    shutil.copytree(MEASURE, adapter_root / MEASURE.name)
    measure = MEASURE
    if hours != DEFAULT_OUTAGE_HOURS:
        measure = DURATION_MEASURE
        shutil.copytree(measure, adapter_root / measure.name)
    annual_measure = None
    if "annual_timesteps_per_hour" in spec:
        annual_measure = adapter_root / ANNUAL_TIMESTEP_MEASURE.name
        shutil.copytree(ANNUAL_TIMESTEP_MEASURE, annual_measure)
    if adapter_digest(adapter_root, hours, annual_measure) != spec["adapter_sha256"]:
        raise ModelError("The scenario adapter changed after submission. Submit a new numbered run.")
    osw = read_json(workflow)
    osw.setdefault("measure_paths", ["measures", "../../measures", "."]).append(str(folder / "scenario_measures"))
    configuration = {"zones": spec["zones"], "annual": spec["scenario"] == "annual", "audit_adapter": True}
    if spec["scenario"] == "annual":
        configuration["annual_calendar_year"] = spec["annual_calendar_year"]
    else:
        configuration.update(outage=spec["scenario"] == "outage", outage_date=spec["outage_date"], start_hour=spec["start_hour"])
        if hours != DEFAULT_OUTAGE_HOURS:
            configuration["outage_hours"] = hours
    osw.setdefault("steps", []).append({"measure_dir_name": measure.name,
                                       "arguments": {"config_json": json.dumps(configuration)}})
    if annual_measure is not None:
        osw["steps"].append({"measure_dir_name": annual_measure.name,
                             "arguments": {"timesteps_per_hour": spec["annual_timesteps_per_hour"]}})
    if spec.get("diagnostic_outputs"):
        diagnostic = adapter_root / DIAGNOSTIC_MEASURE.name
        shutil.copytree(DIAGNOSTIC_MEASURE, diagnostic)
        if tree_digest(diagnostic) != spec["diagnostic_sha256"]:
            raise ModelError("The diagnostic measure changed after submission.")
        payload = spec["diagnostic_outputs"]
        if spec.get("shadow"):
            payload = dict(shadow=spec["shadow"], outputs=payload)
        osw["steps"].append({"measure_dir_name": diagnostic.name,
                             "arguments": {"config_json": json.dumps(payload)}})
    atomic_text(workflow, json.dumps(osw, ensure_ascii=False, indent=2))


def audit_cooling_proxies(connection, zones: set[str], t0: datetime, t1: datetime, interval: int) -> None:
    if not zones:
        return
    expected = {(name, zone.upper()): 0 for name in THERMAL_OUTPUTS for zone in zones}
    records = connection.execute("""
        SELECT d.Name, UPPER(d.KeyValue), t.Year, t.Month, t.Day, t.Hour, t.Minute, t.Interval, r.Value
        FROM ReportData r JOIN ReportDataDictionary d USING (ReportDataDictionaryIndex)
        JOIN Time t USING (TimeIndex) JOIN EnvironmentPeriods e USING (EnvironmentPeriodIndex)
        WHERE e.EnvironmentType=3 AND t.WarmupFlag=0 AND d.ReportingFrequency='Zone Timestep'
          AND d.ScheduleName='BASELINE AUDIT WINDOW' COLLATE NOCASE AND d.Units='W'
          AND d.Name IN (?, ?) ORDER BY t.TimeIndex
    """, THERMAL_OUTPUTS)
    step = timedelta(minutes=interval)
    for name, zone, year, month, day, hour, minute, duration, value in records:
        stamp = datetime(year, month, day) + timedelta(minutes=hour * 60 + minute - duration)
        if (name, zone) in expected and t0 <= stamp < t1:
            if duration != interval or stamp != t0 + step * expected[name, zone]:
                raise ModelError(f"Cooling-proxy audit has duplicate or missing intervals in {zone}.")
            if not isinstance(value, (float, int)) or not abs(value) <= 1e-6:
                raise ModelError(f"Cooling or moisture removal persisted during outage in {zone}.")
            expected[name, zone] += 1
    if any(count != (t1 - t0) // step for count in expected.values()):
        raise ModelError("Cooling-proxy audit lacks complete outage coverage for one or more zones.")


def audit_simulation(simulation: Path, spec: dict) -> dict:
    end = (simulation / "eplusout.end").read_text()
    if not re.search(r"(?<!\d)0 Severe Errors", end):
        raise ModelError("EnergyPlus reported severe errors. Check eplusout.err.")
    if spec.get("shadow") and ",PixelCounting,Periodic,20,15000,SutherlandHodgman,512," not in (
            simulation / "eplusout.eio").read_text():
        raise ModelError("The paired inner-balcony shading run requires PixelCounting 512 on a graphics host.")
    path = simulation / "eplusout.sql"
    with open_outputs(path) as connection:
        if spec["scenario"] == "annual":
            times, _, step = output_series(connection, "Electricity:Facility", "", "J", "Hourly")
            full_year(times, step)
            audit = {"coverage_hours": len(times), "facility_meter": "Electricity:Facility"}
            if "annual_timesteps_per_hour" in spec:
                zone_times, _, interval = output_series(connection, "Zone Mean Air Temperature", spec["zones"][0], "C")
                if interval != 60 // spec["annual_timesteps_per_hour"] or zone_times != times:
                    raise ModelError("The annual simulation did not use the requested 60-minute zone timestep.")
                audit["interval_minutes"] = interval
            return audit

        t0, t1, t2 = outage_window(spec)
        window = (t0 - timedelta(days=LEAD_IN_DAYS), t2)
        grid = ("Schedule Value", "BASELINE GRID AVAILABLE", "")
        meter = ("Electricity:Facility", "", "J")
        readings = output_series_many(connection, [grid, meter], window=window)
        times, availability, interval = readings[grid]
        outage = spec["scenario"] == "outage"
        expected = [0 if outage and t0 <= stamp < t1 else 1 for stamp in times]
        if availability != expected:
            raise ModelError("The simulated grid-control schedule does not match the event and recovery windows.")
        power_times, electricity, _ = readings[meter]
        if power_times != times:
            raise ModelError("Facility electricity and the grid-control schedule use different intervals.")
        maximum = max(abs(value) for stamp, value in zip(times, electricity, strict=True) if t0 <= stamp < t1)
        if outage and maximum > 1e-6:
            raise ModelError(f"Facility electricity persisted during the outage ({maximum:g} J per timestep).")
        zones = set()
        if outage:
            objects = read_input(simulation / "in.idf")["objects"]
            spaces = {obj["id"]: next((ref["name"] for field in obj["fields"] for ref in field.get("references", [])
                                       if ref["type"] == "Zone"), None) for obj in objects if obj["type"] == "Space"}
            for obj in objects:
                if obj["type"] == "OtherEquipment":
                    refs = next((field.get("references", []) for field in obj["fields"]
                                 if field["field"] == "zone_or_zonelist_or_space_or_spacelist_name"), [])
                    if len(refs) != 1 or refs[0]["type"] not in {"Zone", "Space"}:
                        raise ModelError("Cannot audit the cooling proxy: its target is not one zone or space.")
                    ref = refs[0]
                    zone = ref["name"] if ref["type"] == "Zone" else spaces.get(ref["id"])
                    if not zone:
                        raise ModelError("Cannot resolve the zone for a cooling proxy.")
                    zones.add(zone)
            audit_cooling_proxies(connection, zones, t0, t1, interval)
    return {"outage_intervals": (t1 - t0) // timedelta(minutes=interval) if outage else 0, "interval_minutes": interval,
            "continuous_lead_in_days": LEAD_IN_DAYS,
            "event_max_facility_electricity_j_per_interval": maximum, "audited_cooling_proxy_zones": len(zones),
            "grid_schedule_verified": True}


def run_worker(folder: Path, executable: Path) -> None:
    spec = read_json(folder / "experiment.json")
    result = read_json(folder / "result.json")
    finish_run(folder, spec["model"], result, spec["timeout_seconds"], executable,
               configure=lambda workflow: configure_scenario(workflow, folder, spec),
               audit=lambda simulation: audit_simulation(simulation, spec),
               **({"cancel_file": Path(spec["cancel_file"])} if spec.get("cancel_file") else {}))


def scenario_environment(source: Path, record: dict, *, outage_hours=DEFAULT_OUTAGE_HOURS,
                         annual=False) -> tuple[Path, Path, dict]:
    _, workflow, _, weather, deps = resolve_workflow_inputs(source, record)
    adapters = {MEASURE.name, DURATION_MEASURE.name, ANNUAL_TIMESTEP_MEASURE.name}
    if any(step.get("measure_dir_name") in adapters for step in workflow.get("steps", [])):
        raise ModelError("The registered workflow already contains a scenario adapter.")
    executable = resolve_openstudio()
    solver = executable.parent.parent / "EnergyPlus/energyplus"
    annual_measure = ANNUAL_TIMESTEP_MEASURE if annual else None
    fingerprints = {"weather_sha256": fingerprint(weather),
                    "adapter_sha256": adapter_digest(MEASURE.parent, outage_hours, annual_measure),
                    "measure_sha256": {dep["path"]: tree_digest(source / dep["path"])
                                       for dep in deps if dep["kind"] == "measure"},
                    "solver_sha256": fingerprint(solver) if solver.is_file() else None}
    return executable, weather, fingerprints


def diagnostic_conditions(values: dict) -> dict:
    outputs = values.get("diagnostic_outputs", [])
    if not outputs:
        return {}
    if not isinstance(outputs, list) or len(outputs) > 1024 or any(
        not isinstance(row, (tuple, list)) or len(row) != 2 or any(
            not isinstance(value, str) or not value.strip() or any(c in value for c in ",;!\r\n")
            for value in row
        ) for row in outputs
    ):
        raise ModelError("Provide exact safe output keys and EnergyPlus variable names.")
    shadow = any(variable == "Surface Outside Face Sunlit Fraction"
                 for key, variable in outputs)
    return {**({"shadow": "PixelCounting512"} if shadow else {}),
            "diagnostic_outputs": [list(row) for row in sorted({tuple(row) for row in outputs})],
            "diagnostic_sha256": tree_digest(DIAGNOSTIC_MEASURE)}


def run_scenario(values: dict, *, baseline_model=None, cancel_file: Path | None = None) -> dict:
    run_id = values["run_id"]
    action = values["action"]
    candidate_id = values.get("candidate_id")
    if action == "status":
        if candidate_id is None:
            raise ModelError("Use the candidate_id and run_id returned by submit.")
        folder = experiment_folder(candidate_id, run_id)
        if read_json(folder / "experiment.json").get("kind") not in {"scenario", "retrofit_evaluation"}:
            raise ModelError("Use the original tool to read this run type.")
        return experiment_status(candidate_id, run_id)

    scenario = values.get("scenario")
    zones = sorted({name.upper() for name in values.get("zones", [])})
    if not scenario or not zones or any(not zone.strip() or any(char in zone for char in ",;!\n\r") for zone in zones):
        raise ModelError("Provide a scenario and exact EnergyPlus thermal-zone keys.")
    spec = {"kind": "scenario", "scenario": scenario, "zones": zones, "timeout_seconds": values.get("timeout_seconds", 1800)}
    spec.update(diagnostic_conditions(values))
    if cancel_file is not None:
        spec["cancel_file"] = str(cancel_file)
    hours = values.get("outage_hours", DEFAULT_OUTAGE_HOURS)
    if scenario == "annual":
        if {"outage_date", "start_hour", "outage_hours"} & values.keys():
            raise ModelError("Annual simulation uses a normal-power year. Omit outage settings.")
        spec["annual_timesteps_per_hour"] = ANNUAL_TIMESTEPS_PER_HOUR
    else:
        if type(hours) is not int or hours not in OUTAGE_LENGTHS:
            raise ModelError("Select an outage duration of 24, 48, 72 or 168 hours.")
        try:
            day = date.fromisoformat(values.get("outage_date", ""))
            hour = int(values.get("start_hour", "00"))
            if hour not in (0, 12):
                raise ValueError("unsupported outage start hour")
            spec.update(outage_date=day.isoformat(), start_hour=hour)
            if hours != DEFAULT_OUTAGE_HOURS:
                spec["outage_hours"] = hours
            start, _, end = outage_window(spec)
            if (start - timedelta(days=LEAD_IN_DAYS)).year != day.year or end.year != day.year:
                raise ValueError("lead-in or recovery crosses the year boundary")
        except ValueError as error:
            raise ModelError("Use a local outage date YYYY-MM-DD with lead-in and recovery inside the same year.") from error

    if candidate_id is None:
        if "case" in values or "model_id" not in values or "revision" not in values:
            raise ModelError("Use candidate_id with optional case, or a registered model_id and revision.")
        baseline = baseline_model if baseline_model is not None else get_model(values["model_id"], values["revision"])
        baseline_sha = tree_digest(baseline.folder)
        candidate_id = f"base-{baseline_sha[:16]}-{sha256(str(baseline.folder).encode()).hexdigest()[:8]}"
        folder = candidate_path(candidate_id)
        if not folder.exists():
            try:
                create_model_candidate({"candidate_id": candidate_id}, baseline=baseline)
            except OSError:
                if not folder.exists():
                    raise
        model, record = open_candidate(candidate_id)
        if record["baseline"] != baseline.describe() or tree_digest(model.folder) != baseline_sha:
            raise ModelError("The registered baseline copy changed. Restore it or use the matching registered revision.")
        source, model_sha, case = model.folder, baseline_sha, "baseline"
    else:
        if "model_id" in values or "revision" in values:
            raise ModelError("Provide candidate_id or a registered model_id and revision.")
        model, record = open_candidate(candidate_id)
        if record.get("verification", {}).get("status") != "verified":
            raise ModelError("Build and verify the retrofit with build_experiment_model before simulation.")
        case = values.get("case", "candidate")
        # Chat runs the two cases from one verified candidate. Web supplies its
        # own contract-wide output list, identical across all experiment arms.
        operation = record.get("operations", {}).get("measure") or {}
        if (scenario == "outage" and "diagnostic_outputs" not in values
                and any(k in operation.get("parameter", {}) for k in ("board", "strategy", "shade"))):
            from .measures import diagnostic_outputs
            spec.update(diagnostic_conditions({"diagnostic_outputs": diagnostic_outputs([operation], zones)}))
        if ("timeout_seconds" not in values and scenario == "outage"
                and any(k in operation.get("parameter", {}) for k in ("strategy", "shade"))):
            spec["timeout_seconds"] = 7200
        if case == "candidate" and (measure := record.get("operations", {}).get("measure")):
            from .measures import compatible_scenario
            if not compatible_scenario(measure, spec):
                raise ModelError("This measure requires the scenario and dates frozen in its candidate.")
        baseline_sha = record["baseline_sha256"]
        source = model.folder if case == "candidate" else candidate_path(candidate_id) / "baseline"
        model_sha = record["model_sha256"] if case == "candidate" else baseline_sha

    candidate = candidate_path(candidate_id)
    folder = experiment_folder(candidate_id, run_id)
    spec.update(case=case, model=record, baseline_sha256=baseline_sha, model_sha256=model_sha)
    on_submitted = EXPERIMENT_SUBMITTED.get()
    with candidate_lock(candidate):
        if (folder / "experiment.json").is_file():
            saved = read_json(folder / "experiment.json")
            if any(saved.get(key) != value for key, value in spec.items()):
                raise ModelError("The run_id has different inputs or scenario settings. Use a new run_id.")
            if on_submitted is not None:
                on_submitted(candidate_id, run_id)
            return experiment_status(candidate_id, run_id)

        if tree_digest(source) != model_sha:
            raise ModelError("Model files changed after verification. Rebuild from the saved proposal.")
        executable, weather, fingerprints = scenario_environment(source, record, outage_hours=hours,
                                                                  annual=scenario == "annual")
        if scenario == "annual":
            spec["annual_calendar_year"] = annual_weather(weather)
        spec.update(fingerprints)
        folder.mkdir(parents=True, exist_ok=False)
        result = {"status": "preparing", "action": "run", "scenario": scenario, "case": case, "candidate_id": candidate_id,
                  "experiment_id": run_id, "run_id": run_id, "result": display_path(folder / "result.json")}
        atomic_text(folder / "experiment.json", json.dumps(spec, ensure_ascii=False, indent=2))
        atomic_text(folder / "result.json", json.dumps(result, ensure_ascii=False))
        session_root = None
        try:
            session_root = on_submitted(candidate_id, run_id) if on_submitted else None
            copy_model_tree(source, folder / "inputs")
            if tree_digest(folder / "inputs") != model_sha:
                raise ModelError("Model inputs changed during snapshotting.")
            args = [candidate_id, run_id, str(executable)]
            if session_root is not None:
                args.append(str(session_root))
            worker = launch_worker(folder, result, "agent.energyplus.scenario_worker", args, executable)
        except (ModelError, OSError) as error:
            result.update(status="failed", error=str(error))
            atomic_text(folder / "result.json", json.dumps(result, ensure_ascii=False))
            if session_root is not None:
                wake_experiment_listeners(session_root)
            return result
    return wait_for_worker(worker, values.get("wait_seconds", 0), folder)
