"""Read matched pairs of timestep physics evidence for a retrofit."""

from math import fsum
from ..energyplus.insulation import heat_flux_summary, FLUX
from statistics import fmean

from ..energyplus.building_scope import grouped
from ..energyplus.catalog import ModelError
from ..energyplus.run_results import load_simulation_result
from ..workspace import display_path
from .energyplus_sql import open_outputs, output_series
from ..energyplus.measures import implementation


def summarize(values, minutes, times):
    return {"mean": fmean(values), "peak": max(values), "minimum": min(values),
            "first_positive": next((time.isoformat() for time, value in zip(times, values) if value > 1e-8), None),
            "positive_hours": sum(value > 1e-8 for value in values) * minutes / 60,
            "time_integral_value_hours": fsum(values) * minutes / 60}


def compare_diagnostics(baseline, candidate, outputs, windows=None, *, absent_baseline=()):
    before, after = (load_simulation_result(reference) for reference in (baseline, candidate))
    if before.comparison_settings != after.comparison_settings:
        raise ModelError("Physics diagnostics require matched scenario conditions.")
    before_sql, before_idf = before.artifact_paths()
    after_sql, after_idf = after.artifact_paths()
    t0, t1, t2 = after.outage_window()
    windows = windows or {"outage": (t0, t1)}
    rows = []
    with open_outputs(before_sql) as original, open_outputs(after_sql) as modified:
        for key, variable in outputs:
            selectors = [key]
            if key == "*":
                selectors = [entry[0] for entry in modified.execute(
                    "SELECT DISTINCT KeyValue FROM ReportDataDictionary WHERE Name=? COLLATE NOCASE", (variable,))]
            for selector in selectors or ["*"]:
                for name, window in windows.items():
                    row = {"key": selector, "variable": variable, "window": name,
                           "start": window[0].isoformat(), "end": window[1].isoformat()}
                    try:
                        units = modified.execute("""SELECT Units, ReportingFrequency FROM ReportDataDictionary
                            WHERE KeyValue=? COLLATE NOCASE AND Name=? COLLATE NOCASE AND
                            ReportingFrequency IN ('Zone Timestep', 'HVAC System Timestep') AND COALESCE(ScheduleName, '')=''
                            """, (selector, variable)).fetchall()
                        if len(units) != 1:
                            raise ModelError("Missing or ambiguous diagnostic variable in solver output.")
                        unit, frequency = units[0]
                        other, right, other_minutes = output_series(modified, variable, selector, unit, frequency, window=window)
                        try:
                            times, left, minutes = output_series(original, variable, selector, unit, frequency, window=window)
                        except ModelError:
                            if (selector, variable) not in absent_baseline or original.execute(
                                "SELECT 1 FROM ReportDataDictionary WHERE Name=? COLLATE NOCASE AND KeyValue=? COLLATE NOCASE",
                                (variable, selector),
                            ).fetchone():
                                raise
                            times, left, minutes = other, [0.0] * len(right), other_minutes
                            row["baseline_evidence"] = "No corresponding equipment in the verified baseline input."
                        if times != other or minutes != other_minutes:
                            raise ModelError("Baseline and candidate diagnostic time axes differ.")
                        if variable == FLUX and unit == "W/m2":
                            row["flux_wh_m2"] = {k: heat_flux_summary(times, v, minutes)
                                                 for k,v in (("baseline", left), ("candidate", right))}
                        differences = [b - a for a, b in zip(left, right, strict=True)]
                        row.update(status="measured", unit=unit, intervals=len(times), interval_minutes=minutes,
                                   baseline=summarize(left, minutes, times), candidate=summarize(right, minutes, times),
                                   max_absolute_timestep_delta=max(abs(value) for value in differences),
                                   first_difference=next((stamp.isoformat() for stamp, diff in zip(times, differences)
                                                          if abs(diff) > 1e-8), None),
                                   changed_hours=sum(abs(value) > 1e-8 for value in differences) * minutes / 60)
                    except ModelError as error:
                        row.update(status="unavailable", detail=str(error))
                    rows.append(row)
    return {"baseline_sql": display_path(before_sql), "candidate_sql": display_path(after_sql),
            "baseline_idf": display_path(before_idf), "candidate_idf": display_path(after_idf), "outputs": rows}



def measure_diagnostics(baseline, candidate, item):
    measure = implementation(item["type"])
    if not measure.diagnostics:
        return {}
    outputs = measure.diagnostics(item)
    run = load_simulation_result(candidate)
    if grouped(item) and measure.key != "roof_pv":
        requested = {tuple(pair) for pair in run.settings.get("diagnostic_outputs", [])}
        outputs = [pair for pair in outputs if tuple(pair) in requested]
    window = run.outage_window()
    evidence = compare_diagnostics(baseline, candidate, outputs,
                                   measure.diagnostic_windows(*window) if measure.diagnostic_windows else None,
                                   absent_baseline=outputs if measure.missing_baseline else ())
    if "strategy" in item.get("parameter", {}) and measure.key == "natural_ventilation":
        from .door_verification import audit_doors
        evidence["controls_audit"] = audit_doors(load_simulation_result(baseline).artifact_paths()[0],
                                                run.artifact_paths()[0], item, outputs, window)
    if "shade" in item.get("parameter", {}):
        from ..energyplus.window_shading import VARIABLES
        instruments = {name for name, _ in outputs}
        if (run.settings.get("shadow") != "PixelCounting512" or not instruments
                or set(outputs) != {(name, v) for name in instruments for v in VARIABLES}
                or any(r["status"] != "measured" for r in evidence["outputs"])):
            raise ModelError("Expected matched pixel shading, sunlit fraction and solar power series.")
    if "board" in item.get("parameter", {}):
        rows = evidence["outputs"]
        if not rows or any(r.get("status") != "measured" or "flux_wh_m2" not in r for r in rows):
            raise ModelError("Insulation verification requires matched, complete inner-face heat flux series.")
        response_key = "wall_response" if item["type"] == "wall_insulation" else "roof_response"
        evidence[response_key] = {"board_id": item["id"], "surfaces": [r["key"] for r in rows],
                                  "flux_changed": any(r["changed_hours"] > 0 for r in rows)}
    if measure.audit_diagnostics:
        evidence["controls_audit"] = measure.audit_diagnostics(evidence, item)
    return evidence



def paired_measure_evidence(before, after):
    record = after.settings["model"]
    item = record["operations"]["measure"]
    if item["type"] == "window_shading" and "shade" in item["parameter"]:
        from ..energyplus.exterior_shade import prepare
        _, control = before.artifact_paths()
        _, modified = after.artifact_paths()
        receipt = record["verification"]["measures"][item["type"]]
        checked = implementation(item["type"]).verify(control, modified, prepare(item), receipt)
        return {"verified_window_panels": checked["target_count"], "shade_surfaces": len(checked["shades"]),
                "physical_evidence": measure_diagnostics(before.reference, after.reference, item)}
    if item["type"] == "natural_ventilation" and "strategy" in item["parameter"]:
        from ..energyplus.door_controls import prepare
        _, control = before.artifact_paths()
        _, modified = after.artifact_paths()
        receipt = record["verification"]["measures"][item["type"]]
        checked = implementation(item["type"]).verify(control, modified, prepare(item), receipt)
        return {"verified_doors": checked, "physical_evidence": measure_diagnostics(
            before.reference, after.reference, item)}
    return paired_insulation_evidence(before, after)


def paired_insulation_evidence(before, after):
    """Verify the actual insulation bindings and response for a chat A/B pair."""
    record = after.settings["model"]
    item = record["operations"]["measure"]
    board = item["parameter"].get("board")
    if not board:
        return {}
    _, control = before.artifact_paths()
    _, modified = after.artifact_paths()
    receipt = record["verification"]["measures"][item["type"]]
    checked = implementation(item["type"]).verify(
        control, modified, (item["target"]["members"], board), receipt)
    kind = "wall" if item["type"] == "wall_insulation" else "roof"
    return {kind+"_board": board, "verified_"+kind+"s": checked["target_count"],
            "physical_evidence": measure_diagnostics(before.reference, after.reference, item)}
