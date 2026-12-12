"""Deterministic multi-zone scores and the workbench's annual report rows."""

from math import fsum, isfinite

from ..energyplus.catalog import ModelError
from ..metrics.resilience import THRESHOLDS
from .outage_catalog import METRICS, METRIC_NAMES


SCORE_METHOD = {"version": 1, "degree_hours_scale_c_h": 240, "event_hours": 24,
                "peak_excess_scale_c": 10, "recovery_hours": 72, "metric_weight": 0.2}


def resilience_score(zones: dict, index: str, method: dict | None = None) -> dict:
    """Equal-weight dimensionless burden, converted to a 0–100 higher-is-better score."""
    def value(row, field, limit=None, censor=None):
        reading = row.get(field)
        if reading is None and censor and row.get(censor[0]) in censor[1]:
            return limit
        if type(reading) not in (int, float) or not isfinite(reading):
            raise ModelError(f"Missing valid resilience input: {field}.")
        return reading

    method = SCORE_METHOD if method is None else method
    zone_scores = {}
    event, recovery_limit = method["event_hours"], method["recovery_hours"]
    for zone, indices in zones.items():
        row = indices[index]
        first = value(row, "time_to_first_exceedance_h", event,
                      ("first_exceedance_status", {"not_exceeded_during_24h", "not_exceeded_during_event"}))
        recovery = value(row, "recovery_time_h", recovery_limit, ("recovery_status", {"not_recovered_in_72h"}))
        components = {"degree_hours_c_h": max(0, value(row, "degree_hours_c_h")) / method["degree_hours_scale_c_h"],
                      "exceedance_duration_h": max(0, value(row, "exceedance_duration_h")) / event,
                      "peak_index_c": max(0, value(row, "peak_index_c") - THRESHOLDS[index]) / method["peak_excess_scale_c"],
                      "time_to_first_exceedance_h": max(0, event - first) / event,
                      "recovery_time_h": max(0, recovery) / recovery_limit}
        burden = fsum(components.values()) * method["metric_weight"]
        zone_scores[zone] = {"score": 100 / (1 + burden), "burden": burden, "components": components,
                             "censored": [name for name in ("time_to_first_exceedance_h", "recovery_time_h") if row.get(name) is None]}
    if not zone_scores:
        raise ModelError("The resilience score requires at least one evaluated zone.")
    average = fsum(data["burden"] for data in zone_scores.values()) / len(zone_scores)
    return {"score": 100 / (1 + average), "zones": zone_scores, "method": method}


def outage_rows(result: dict, index: str) -> list[dict]:
    return [{**METRICS[f"{index}.{key}"], **metrics[index][key], "zone": zone}
            for zone, metrics in result["metrics"].items() for key in METRIC_NAMES]


def baseline_analysis(baseline: dict, index: str | None, primary: str | None) -> str:
    if score := baseline.get("score"):
        summary = f"断电基准综合指数为 {score['score']:.2f} 分。"
        zone, details = max(score["zones"].items(), key=lambda row: row[1]["burden"])
        if not details["burden"]:
            return summary + " 所选热区的标准化负担为零。"
        contributors = details["components"]
        metric = METRICS[f"{index}.{max(contributors, key=contributors.get)}"]["label"]
        return summary + f" {zone} 的标准化热负担最高，贡献最大的分项是 {metric}。"
    metric = METRICS.get(primary)
    value = baseline.get("metrics", {}).get(primary)
    if metric and type(value) in (int, float):
        return f"基准的{metric['label']}为 {value:.2f} {metric['unit']}。"
    return ""


ANNUAL_FIELDS = {
    "cooling_demand": (("total_kwh_th", "累计供冷需求", "kWhₜₕ/a"), ("sensible_kwh_th", "显热供冷", "kWhₜₕ/a"),
                       ("latent_kwh_th", "潜热供冷", "kWhₜₕ/a"), ("total_kwh_th_per_m2", "供冷需求强度", "kWhₜₕ/(m²·a)"),
                       ("sensible_kwh_th_per_m2", "显热供冷强度", "kWhₜₕ/(m²·a)"), ("latent_kwh_th_per_m2", "潜热供冷强度", "kWhₜₕ/(m²·a)")),
    "peak_cooling_load": (("thermal_kw", "同时峰值冷负荷", "kWₜₕ"),),
    "hvac_electricity": (("kwh_el", "空调系统用电", "kWhₑₗ/a"),),
    "facility_electricity": (("kwh_el", "整楼用电", "kWhₑₗ/a"), ("kwh_el_per_m2", "整楼用电强度", "kWhₑₗ/(m²·a)")),
    "occupied_overheat": (("overheated_occupied_hours", "占用时段过热", "h/a"),
                          ("nighttime_overheated_occupied_hours", "卧室夜间过热", "h/a"),
                          ("unmet_cooling_occupied_hours", "未达制冷设定", "h/a")),
}


def annual_rows(evaluation: dict, candidate: dict, groups: list[str], bedroom_zones: list[str],
                *, baseline_only: bool = False) -> list[dict]:
    rows = []
    for group in groups:
        group_data = evaluation["metrics"][group]
        if group == "occupied_overheat" and (zones := candidate[group].get("zones")):
            entries = [(zone, group_data.get(zone, {})) for zone in zones]
        else:
            entries = [(None, group_data)]
        for zone, data in entries:
            reported = candidate[group].get("zones", {}).get(zone, {}) if zone else candidate[group]
            for field, label, unit in ANNUAL_FIELDS[group]:
                if field == "nighttime_overheated_occupied_hours" and zone not in bedroom_zones:
                    continue
                item = data.get(field, {"status": "unavailable"})
                context = reported.get("reason") or (reported.get("unmet_cooling", {}).get("reason") if field == "unmet_cooling_occupied_hours" else None)
                context = context or data.get("reason") or reported.get("coverage_scope") or reported.get("scope")
                if field.endswith("_per_m2"):
                    intensity = reported.get("intensity", {})
                    area = intensity.get("floor_area_m2") or reported.get("conditioned_area_m2")
                    if area:
                        context = f"{context or ''} 面积 {area:,.2f} m²。".strip()
                    elif intensity.get("reason"):
                        context = intensity["reason"]
                if group == "hvac_electricity" and reported.get("meters"):
                    context = f"{context or ''} · {', '.join(reported['meters'])}".strip()
                if group == "peak_cooling_load" and reported.get("interval_minutes"):
                    start = reported["interval_start"][5:16].replace("T", " ")
                    case = "基准" if baseline_only else "候选"
                    context = f"同一时刻汇总，间隔 {reported['interval_minutes']} 分钟。{case}峰值时段起点 {start}。"
                if group == "occupied_overheat" and zone and context is None:
                    before = candidate[group]
                    context = f"室内气温 > {before['threshold_c']:g} °C。依据：{before['threshold_basis']}。"
                    if field == "nighttime_overheated_occupied_hours":
                        context += " 夜间 22:00–07:00。"
                rows.append({"id": f"annual.{group}.{field}", "group": group, "label": label, "unit": unit,
                             "direction": "min", "zone": zone, "context": context, **item})
    return rows
