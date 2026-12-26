"""Create dated B518 setpoint/availability overrides for pre- and post-outage cooling."""

from datetime import date, timedelta

from .catalog import ModelError, read_json
from .envelope import approved_revision, field
from .inspection import input_path, read_input
from .measure_options import candidate
from .openstudio_edit import edit_seed
from .taoyuan_controls import CONFIG, EVENT
from .schedule_readback import schedule_profiles


SETPOINT = "B518 Daily Cooling Setpoint Hypothesis"
AC = "B518 AC On Window Closed"
WINDOW = "B518 Window Open AC Off"
EMS = "B518 Sensible Cooling Rate"
WINDOWS = {"precooling": ("2026-08-08", 21 * 60, 24 * 60), "recooling": ("2026-08-10", 0, 3 * 60)}


def _options(kind, model, zones):
    config = read_json(CONFIG)
    if (not approved_revision(model, config)
            or zones is not None and config["zone"] not in zones):
        return
    source, _ = input_path(model, "source")
    objects = read_input(source)["objects"]
    by_name = {obj["name"]: obj for obj in objects if obj["type"] == "OS:Schedule:Ruleset"}
    if not {SETPOINT, AC, WINDOW} <= by_name.keys():
        return
    sensors = {obj["name"]: field(obj, "outputvariableoroutputmeterindexkeyname").get("value")
               for obj in objects if obj["type"] == "OS:EnergyManagementSystem:Sensor"}
    if sensors.get("B518RemoteSetting") != SETPOINT or sensors.get("B518Available") != AC:
        return
    day, start, end = WINDOWS[kind]
    profiles = schedule_profiles(source, {SETPOINT}, date.fromisoformat(day))
    baseline = profiles[SETPOINT][start]
    target = {"name": config["zone"], "zone": config["zone"], "object_id": by_name[SETPOINT]["id"],
              "schedule_ids": {name: by_name[name]["id"] for name in (SETPOINT, AC, WINDOW)},
              "required_scenario": EVENT, "phase": kind, "date": day, "start_minute": start, "end_minute": end,
              "basis": "B518 dynamic cooling surrogate. Only the specified three powered hours are overridden."}
    for value in (21.0, 22.0):
        if value < baseline:
            yield candidate(kind, target, "cooling_setpoint", value, baseline, "°C")


def precooling_options(model, windows, zones):
    return _options("precooling", model, zones)


def recooling_options(model, windows, zones):
    return _options("recooling", model, zones)


def prepare(model, item, *, legacy):
    return {**item["target"], "schedules": {SETPOINT: item["parameter"]["value"], AC: 1.0, WINDOW: 0.0}}


def apply(seed, prepared):
    day = date.fromisoformat(prepared["date"])
    start, end = prepared["start_minute"], prepared["end_minute"]
    profiles = schedule_profiles(seed, prepared["schedules"], day)
    intervals = {}
    for key, values in profiles.items():
        values[start:end] = [prepared["schedules"][key]] * (end - start)
        intervals[key] = [(minute, setting) for minute, setting in enumerate(values, 1)
                          if minute == len(values) or setting != values[minute]]
    return edit_seed(seed, "cooling_schedule.rb", {**prepared, "intervals": intervals})


def verify(before, after, prepared, receipt):
    date_value = date.fromisoformat(prepared["date"])
    start, end = prepared["start_minute"], prepared["end_minute"]
    for day in (date_value - timedelta(days=1), date_value, date_value + timedelta(days=1)):
        originals = schedule_profiles(before, prepared["schedules"], day)
        actual = schedule_profiles(after, prepared["schedules"], day)
        expected = {key: (values[:start] + [prepared["schedules"][key]] * (end - start) + values[end:]
                          if day == date_value else values) for key, values in originals.items()}
        if actual != expected:
            raise ModelError(f"Cooling controls do not match the approved time window on {day}.")
    return {"value": prepared["schedules"][SETPOINT], "date": prepared["date"], "start_minute": start,
            "end_minute": end, "availability": 1, "window_availability": 0}


def describe(item):
    target, parameter = item["target"], item["parameter"]
    return (f"在 {target['date']} {target['start_minute'] // 60:02d}:00–{target['end_minute'] // 60:02d}:00 "
            f"开启制冷并闭窗，设温 {parameter['value']:g}°C。",
            [{"view": "source", "object_id": identity, "observation": f"现用 B518 控制日程 {name}。"}
             for name, identity in target["schedule_ids"].items()],
            "检验限定供电窗口内实际制冷是否改变断电热暴露或复冷时间。")


def diagnostics(item):
    return [(SETPOINT, "Schedule Value"), (AC, "Schedule Value"), (WINDOW, "Schedule Value"), ("EMS", EMS)]



def diagnostic_windows(t0, t1, t2):
    return {"pre": (t0 - timedelta(hours=3), t0), "outage": (t0, t1), "recovery": (t1, t1 + timedelta(hours=3))}



def audit_diagnostics(proof, item):
    rows = {(row["key"].upper(), row["variable"], row["window"]): row for row in proof["outputs"]
            if row["status"] == "measured"}
    try:
        outage = rows["EMS", EMS, "outage"]["candidate"]
        window = "pre" if item["type"] == "precooling" else "recovery"
        cooling = rows["EMS", EMS, window]["candidate"]
        setpoint = rows[SETPOINT.upper(), "Schedule Value", window]["candidate"]
        available = rows[AC.upper(), "Schedule Value", window]["candidate"]
        open_window = rows[WINDOW.upper(), "Schedule Value", window]["candidate"]
    except KeyError as error:
        raise ModelError("Missing timed cooling read-back or delivered cooling evidence.") from error
    if (not is_zero(outage) or cooling["peak"] <= 0 or setpoint["peak"] != item["parameter"]["value"]
            or setpoint["minimum"] != setpoint["peak"] or available["minimum"] != 1 or not is_zero(open_window)):
        raise ModelError("Timed cooling failed the setpoint, powered-window or outage audit.")
    delivery = rows["EMS", EMS, window]
    return {"event_cooling_peak_w": outage["peak"],
            "delivery_changed_hours": delivery.get("changed_hours"),
            "baseline_window_mean_sensible_cooling_w": delivery.get("baseline", {}).get("mean"), "controlled_window": window,
            "controlled_window_mean_sensible_cooling_w": cooling["mean"]}


def is_zero(summary):
    return max(abs(summary["peak"]), abs(summary["minimum"])) <= 1e-8
