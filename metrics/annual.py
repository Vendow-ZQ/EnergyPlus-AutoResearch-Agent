"""Calculate annual thermal demand, electricity and occupied comfort from SQL."""

from math import fsum
from hashlib import sha256

from ..energyplus.catalog import ModelError
from .energyplus_sql import full_year, output_series, weighted_hourly_energy


KWH = 3_600_000
COOLING_DEFAULTS = {"sensible_output": "Zone Ideal Loads Supply Air Sensible Cooling Energy",
                    "latent_output": "Zone Ideal Loads Supply Air Latent Cooling Energy"}


def summary_area(connection, name: str) -> float:
    rows = connection.execute("""
        SELECT Value FROM TabularDataWithStrings WHERE ReportName='AnnualBuildingUtilityPerformanceSummary'
          AND ReportForString='Entire Facility' AND TableName='Building Area' AND RowName=? AND ColumnName='Area' AND Units='m2'
    """, (name,)).fetchall()
    if len(rows) != 1 or not float(rows[0][0]) > 0:
        raise ModelError(f"Missing positive building area in SQL: {name}.")
    return float(rows[0][0])


def annual_metrics(connection, zones: list[str], method: dict) -> dict:
    times, facility, step = output_series(connection, "Electricity:Facility", "", "J", "Hourly")
    full_year(times, step)

    def energy(name, key=""):
        stamps, series, _ = output_series(connection, name, key, "J", "Hourly")
        if stamps != times or any(quantity < 0 for quantity in series):
            raise ModelError(f"Unmatched hourly intervals or negative energy for {name} [{key or 'meter'}].")
        return series

    def available(calculate):
        try:
            return {"status": "available", **calculate()}
        except (ModelError, ValueError) as error:
            return {"status": "unavailable", "reason": str(error)}

    def get_peak(totals):
        peak = max(range(len(totals)), key=totals.__getitem__)
        return {"thermal_kw": totals[peak] / (step * 60 * 1000),
                "interval_start": times[peak].isoformat(), "interval_minutes": step}

    def cooling_demand():
        inputs = method.get("cooling_sources")
        if not inputs:
            raise ModelError("Identify the complete building cooling demand outputs and representation weights.")
        sensible, latent = (
            weighted_hourly_energy(connection, method.get(kind, default), inputs, times)
            for kind, default in COOLING_DEFAULTS.items()
        )
        simultaneous = [s + l for s, l in zip(sensible, latent, strict=True)]
        kwh = {"sensible_kwh_th": fsum(sensible) / KWH, "latent_kwh_th": fsum(latent) / KWH,
               "total_kwh_th": fsum(simultaneous) / KWH}
        result = {**kwh, "coverage_scope": method["cooling_scope"]}
        area = available(lambda: {"m2": method["conditioned_area_m2"]} if "conditioned_area_m2" in method
                         else {"m2": summary_area(connection, "Net Conditioned Building Area")})
        if area["status"] == "available":
            result.update(conditioned_area_m2=area["m2"],
                          intensity={f"{key}_per_m2": value / area["m2"] for key, value in kwh.items()})
        else:
            result["intensity"] = area
        return result, get_peak(simultaneous)

    try:
        demand, peak = cooling_demand()
        demand, peak = ({"status": "available", **metric} for metric in (demand, peak))
    except (ModelError, ValueError) as error:
        demand = peak = {"status": "unavailable", "reason": str(error)}

    def hvac_electricity():
        meters = method.get("hvac_meters", ["Electricity:HVAC"])
        return {"kwh_el": fsum(fsum(energy(name)) for name in meters) / KWH, "meters": meters,
                "scope": method.get("hvac_scope", "EnergyPlus Electricity:HVAC meter scope")}

    def occupied():
        threshold = method.get("threshold_c")
        if threshold is None:
            raise ModelError("Supply an occupied-zone air-temperature threshold and its basis.")
        if not zones:
            raise ModelError("Specify occupied thermal-zone keys for this annual run.")
        buildings = {}
        for zone in zones:
            def occupancy_result():
                stamps, air, native_step = output_series(connection, "Zone Mean Air Temperature", zone, "C")
                occ_times, people, _ = output_series(connection, "Zone People Occupant Count", zone, "")
                full_year(stamps, native_step)
                if stamps != occ_times or any(value < 0 for value in people):
                    raise ModelError(f"Invalid occupancy coverage in {zone}.")
                occupied_steps = bytes(person > 0 for person in people)
                windows = [present and temp > threshold for present, temp in zip(occupied_steps, air, strict=True)]
                row = {"occupied_hours": sum(occupied_steps) * native_step / 60,
                       "occupied_schedule_sha256": sha256(occupied_steps).hexdigest(),
                       "overheated_occupied_hours": sum(windows) * native_step / 60}
                if zone in method.get("bedroom_zones", []):
                    start, end = method.get("night_start_hour", 22), method.get("night_end_hour", 7)
                    night = [hour.hour >= start or hour.hour < end if start > end else start <= hour.hour < end
                             for hour in stamps]
                    row.update(night_window=[start, end],
                               nighttime_occupied_hours=sum(p > 0 and n for p, n in zip(people, night, strict=True)) * native_step / 60,
                               nighttime_overheated_occupied_hours=sum(h and n for h, n in zip(windows, night, strict=True)) * native_step / 60)
                try:
                    unmet_times, unmet, _ = output_series(connection, "Zone Cooling Setpoint Not Met While Occupied Time", zone, "hr")
                    if unmet_times != stamps or any(not 0 <= hours <= native_step / 60 + 1e-9 for hours in unmet):
                        raise ModelError("Unmet cooling time does not align with the occupied thermal series.")
                    row["unmet_cooling_occupied_hours"] = fsum(unmet)
                except ModelError as error:
                    row["unmet_cooling"] = {"status": "unavailable", "reason": str(error)}
                return row
            buildings[zone] = available(occupancy_result)
        return {"threshold_c": threshold, "threshold_basis": method["threshold_basis"], "zones": buildings}

    total = fsum(facility) / KWH
    facility_report = {"status": "available", "kwh_el": total, "meter": "Electricity:Facility",
                       "scope": "All electricity counted by the facility meter, including common areas when modeled."}
    facility_report["end_use_meters"] = {
        name: available(lambda: {"kwh_el": fsum(energy(name)) / KWH})
        for name in ("InteriorLights:Electricity", "InteriorEquipment:Electricity", "ExteriorLights:Electricity")
    }
    facility_report["intensity"] = available(lambda: building_intensity(connection, total))
    return {"coverage_hours": len(times), "calendar": {"year": times[0].year, "hours": len(times)},
            "cooling_demand": demand, "peak_cooling_load": peak,
            "hvac_electricity": available(hvac_electricity), "facility_electricity": facility_report,
            "occupied_overheat": available(occupied)}


def building_intensity(connection, total: float) -> dict:
    area = summary_area(connection, "Total Building Area")
    return {"floor_area_m2": area, "kwh_el_per_m2": total / area}
