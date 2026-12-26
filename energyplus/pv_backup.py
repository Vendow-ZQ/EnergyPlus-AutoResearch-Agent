"""Replay emergency AC service from audited, disconnected EnergyPlus PV output."""

import argparse
import json
from dataclasses import dataclass
from math import fsum, isfinite

from ..metrics.energyplus_sql import open_outputs, output_series_many
from ..workspace import fingerprint
from .catalog import ModelError
from .inspection import read_input
from .roof_pv import AC, DC
from .run_results import load_simulation_result


def _number(value, label, *, minimum=0, maximum=None):
    if (type(value) not in (float, int) or not isfinite(value) or value < minimum
            or (maximum is not None and value > maximum)):
        raise ModelError(f"Invalid {label}: {value!r}.")
    return value


@dataclass(frozen=True)
class Battery:
    """AC-coupled storage. Energy above the reserved minimum is usable."""

    capacity_kwh: float
    initial_kwh: float
    reserve_kwh: float
    charge_kw: float
    discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float

    def __post_init__(self):
        for name in ("capacity_kwh", "charge_kw", "discharge_kw", "charge_efficiency", "discharge_efficiency"):
            maximum = 1 if name.endswith("efficiency") else None
            if not _number(getattr(self, name), name, maximum=maximum):
                raise ModelError(f"{name} must be positive.")
        _number(self.reserve_kwh, "reserve_kwh", maximum=self.capacity_kwh)
        _number(self.initial_kwh, "initial_kwh", minimum=self.reserve_kwh, maximum=self.capacity_kwh)


def dispatch(dc_kw, *, interval_minutes, critical_kw, mode, inverter_kw, inverter_efficiency, battery=None):
    """Serve one aggregate critical load. PV first, then AC storage, no grid or export."""
    if mode not in ("grid_only", "island"):
        raise ModelError("Specify grid_only or island explicitly.")
    if mode == "grid_only" and battery is not None:
        raise ModelError("Grid-only control excludes backup storage.")
    if not _number(inverter_kw, "inverter_kw") or not _number(inverter_efficiency, "inverter_efficiency", maximum=1):
        raise ModelError("PV inverter power and efficiency must be positive.")
    if not dc_kw or type(interval_minutes) is not int or not 1 <= interval_minutes <= 60:
        raise ModelError("Empty PV series or invalid interval.")
    if type(critical_kw) in (int, float):
        critical_kw = [critical_kw] * len(dc_kw)
    if not isinstance(critical_kw, (tuple, list)) or len(critical_kw) != len(dc_kw):
        raise ModelError("Provide a constant critical load or one kW value per outage interval.")
    dt = interval_minutes / 60
    energy = battery.initial_kwh if battery else 0.0
    rows = []
    for pv, demand in zip(dc_kw, critical_kw, strict=True):
        _number(pv, "PV kW")
        _number(demand, "critical kW")
        ac = min(pv * inverter_efficiency, inverter_kw) if mode == "island" else 0.0
        direct = min(ac, demand)
        charge = discharge = 0.0
        if battery and ac > demand:
            room = max(battery.capacity_kwh - energy, 0)
            charge = min(ac - demand, battery.charge_kw, room / (dt * battery.charge_efficiency))
            energy += charge * dt * battery.charge_efficiency
        elif battery and demand > ac:
            usable = max(energy - battery.reserve_kwh, 0)
            discharge = min(demand - ac, battery.discharge_kw, usable * battery.discharge_efficiency / dt)
            energy -= discharge * dt / battery.discharge_efficiency
        rows.append(dict(pv_dc_kw=pv, available_ac_kw=ac, curtailed_ac_kw=ac - direct - charge,
                         demand_kw=demand, served_kw=direct + discharge, unmet_kw=demand - direct - discharge,
                         charge_kw=charge, discharge_kw=discharge, end_kwh=energy))

    fields = ("pv_dc", "available_ac", "curtailed_ac", "demand", "served", "unmet", "charge", "discharge")
    totals = {name + "_kwh": dt * fsum(row[name + "_kw"] for row in rows) for name in fields}
    first_loss = next((i for i, row in enumerate(rows) if row["unmet_kw"] > 1e-9), len(rows))
    totals.update(end_kwh=energy, hours_before_first_shortfall=first_loss * dt)
    return {"mode": mode, "interval_minutes": interval_minutes, "totals": totals, "steps": rows}


def outage_supply(candidate_id, config, run_id="outage"):
    """Read every array from the audited IDF and SQL. The dispatch is a counterfactual."""
    run = load_simulation_result(dict(candidate_id=candidate_id, run_id=run_id, source="scenario"))
    start, stop, _ = run.outage_window()
    if (run.scenario != "outage" or run.role != "candidate" or not run.audit.get("grid_schedule_verified")
            or run.audit.get("event_max_facility_electricity_j_per_interval") != 0):
        raise ModelError("Expected an audited, unpowered outage candidate.")
    sql, idf = run.artifact_paths()
    hashes = {path.name: fingerprint(path) for path in (idf, sql)}
    if any(run.state.get("artifact_sha256", {}).get(name) != value for name, value in hashes.items()):
        raise ModelError("Solver inputs or outputs differ from their recorded hashes.")
    equipment = read_input(idf)["objects"]
    generators = [obj["name"] for obj in equipment if obj["type"] == "Generator:Photovoltaic"]
    inverters = [obj["name"] for obj in equipment if obj["type"] == "ElectricLoadCenter:Inverter:Simple"]
    if not generators or not inverters or len(set(generators)) != len(generators):
        raise ModelError("Expected solar arrays and simple grid-tied inverters.")
    requests = [(DC, key, "W") for key in generators] + [(AC, key, "W") for key in inverters]
    with open_outputs(sql) as connection:
        series = output_series_many(connection, requests, window=(start, stop))
    times, _, minutes = series[requests[0]]
    arrays = []
    for (variable, _, _), (timestamps, values, step) in series.items():
        if times != timestamps or minutes != step or step != run.audit["interval_minutes"]:
            raise ModelError("PV time axes do not match the outage audit.")
        if variable == DC:
            if min(values) < 0:
                raise ModelError("Negative PV generation in SQL.")
            arrays.append(values)
        elif any(abs(value) > 1e-8 for value in values):
            raise ModelError("Expected zero AC output from disconnected grid inverters.")
    parameters = dict(config)
    if parameters.get("battery") is not None:
        parameters["battery"] = Battery(**parameters["battery"])
    dc_kw = [fsum(values) / 1000 for values in zip(*arrays, strict=True)]
    result = dispatch(dc_kw, interval_minutes=minutes, **parameters)
    result.update(source=run.reference, artifact_sha256=hashes, arrays=len(arrays), inputs=config,
                  outage_start=start.isoformat(), outage_end=stop.isoformat(), thermal_feedback=False)
    for row, time in zip(result["steps"], times, strict=True):
        row["time"] = time.isoformat()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate_id")
    parser.add_argument("config", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--run-id", default="outage")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    try:
        report = outage_supply(args.candidate_id, json.load(args.config), args.run_id)
    except (ModelError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    if args.summary:
        del report["steps"]
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
