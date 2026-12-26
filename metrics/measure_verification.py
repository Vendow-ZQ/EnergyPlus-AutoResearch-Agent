"""Read matched pairs of timestep physics evidence for a retrofit."""

from math import fsum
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
    if measure.audit_diagnostics:
        evidence["controls_audit"] = measure.audit_diagnostics(evidence, item)
    return evidence
