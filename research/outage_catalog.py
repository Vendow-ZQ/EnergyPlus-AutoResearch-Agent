"""Discover the weather and verified glazing targets available to the workbench."""

from datetime import date
from pathlib import Path

from ..energyplus.catalog import ModelError, ModelRevision, get_model, list_models, local_path
from ..energyplus.inspection import input_path, read_input, workflow_info
from ..energyplus.glazing import selectable_windows
from ..energyplus.scenario_runs import annual_weather


METRIC_NAMES = {
    "degree_hours_c_h": ("超限度时", "°C·h", "min"),
    "exceedance_duration_h": ("超限时长", "h", "min"),
    "peak_index_c": ("断电峰值", "°C", "min"),
    "time_to_first_exceedance_h": ("首次超限时间", "h", "max"),
    "recovery_time_h": ("复电后恢复时间", "h", "min"),
}
METRICS = {f"{index}.{key}": {"id": f"{index}.{key}", "label": f"{index} {label}",
                             "unit": unit, "direction": direction}
           for index in ("HI", "SET") for key, (label, unit, direction) in METRIC_NAMES.items()}

ANNUAL_GROUPS = {
    "cooling_demand": "全年累计供冷需求",
    "peak_cooling_load": "全年峰值冷负荷",
    "hvac_electricity": "全年空调系统用电",
    "facility_electricity": "全年整楼用电与用电强度",
    "occupied_overheat": "全年占用时段过热小时",
}


def epw_dates(path: Path) -> tuple[str, str]:
    with path.open("rb") as stream:
        for _ in range(8):
            stream.readline()
        first = stream.readline()
        stream.seek(max(0, path.stat().st_size - 8192))
        lines = stream.read().splitlines()
    try:
        start, end = (date(*(int(value) for value in row.split(b",")[:3])).isoformat()
                      for row in (first, lines[-1]))
    except (IndexError, TypeError, ValueError) as error:
        raise ModelError(f"无法读取天气日期范围：{path.name}") from error
    return start, end


def inventory() -> tuple[list[dict], dict[str, tuple[Path, dict]]]:
    models, weather = [], {}
    for row in list_models()["models"]:
        if row["format"] != "osw":
            continue
        model = get_model(row["model_id"], row["revision"])
        try:
            _, dependencies = workflow_info(model)
        except ModelError:
            continue
        default = next((item["path"] for item in dependencies if item["kind"] == "weather" and item["status"] == "present"), None)
        key = f"{row['model_id']}/{row['revision']}"
        for epw in sorted(model.folder.rglob("*.epw")):
            try:
                relative = epw.relative_to(model.folder).as_posix()
                path = local_path(model.folder, relative)
                start, end = epw_dates(path)
            except (ModelError, OSError):
                continue
            identity = f"{key}/{relative}"
            weather[identity] = (path, {"id": identity, "name": path.name, "model_title": row["title"], "start": start, "end": end})
        default_id = f"{key}/{default}"
        if default_id in weather:
            model_info = {**row, "id": key, "weather_id": default_id}
            models.append(model_info)
    return models, weather


def annual_inventory(weather: dict[str, tuple[Path, dict]]) -> dict[str, tuple[Path, dict]]:
    choices = {}
    for identity, (path, info) in weather.items():
        if info["start"][5:] == "01-01" and info["end"][5:] == "12-31":
            choices[identity] = path, info
    from ..energyplus import catalog

    library = catalog.MODEL_ROOT.parent.parent / "models"
    for model in ("taoyuan_11a_b_l0", "liyuan_2_tower"):
        for path in sorted((library / model / "inputs" / "weather").glob("*TMY*.epw")):
            canonical = path.resolve()
            if not canonical.is_relative_to(library.resolve()):
                continue
            choices[f"annual/{model}/{path.name}"] = canonical, {"id": f"annual/{model}/{path.name}",
                    "name": path.name, "model_title": "桃源" if model.startswith("taoyuan") else "荔园"}
    valid = {}
    for identity, (path, info) in choices.items():
        try:
            annual_weather(path)
        except (ModelError, OSError):
            continue
        valid[identity] = path, info
    return valid


def selectable_zones(model: ModelRevision) -> list[str]:
    seed, _ = input_path(model, "source")
    return sorted({obj["name"] for obj in read_input(seed)["objects"] if obj["type"] == "OS:ThermalZone" and obj["name"]})
