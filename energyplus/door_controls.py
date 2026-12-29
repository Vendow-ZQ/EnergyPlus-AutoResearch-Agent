"""Room-local inner glass door strategies for calibrated open-balcony models."""
from pathlib import Path

from .catalog import ModelError, read_json
from .inner_balcony import MIXING, inventory, value
from .inspection import input_path, read_input
from .measure_options import candidate
from .envelope import surface_bindings, unchanged_bindings

LIBRARY = Path(__file__).resolve().parents[1] / "configs/cases/inner_door_v1.json"
GRID = "DoorGridAvailable"
FRACTION = "Always On Fraction"
POWER = "Baseline Grid Available"
TEMP = "Zone Mean Air Temperature"
HUMIDITY = "Zone Air Humidity Ratio"
HEAT = tuple("Zone Mixing " + v + " Energy" for v in
             ("Sensible Heat Gain", "Sensible Heat Loss", "Latent Heat Gain", "Latent Heat Loss"))


def catalog():
    data = read_json(LIBRARY)
    result = {}
    for row in data["policies"]:
        key = f"door-{data['version']}-{row['id']}"
        if (key in result or row["control"] not in {"closed", "open", "night", "temperature",
                                                     "temperature_humidity", "enthalpy"}
                or (row["control"] == "temperature" and row.get("delta_c") not in (0, 1, 2))):
            raise ModelError("Invalid door strategy catalog.")
        result[key] = dict(row, id=key, basis=data["basis"])
    return result


def flow_rates(path, members):
    """Use the calibrated IDF rates. The pre-calibration seed can have different flows."""
    mixing = {o["name"]: o for o in read_input(path)["objects"] if o["type"] == "ZoneMixing"}
    for row in members:
        prefix = "BalconyTransfer_" + row["zone"].removeprefix("TZ_")
        for stage, key in enumerate(("base_m3_s", "extra_m3_s")):
            a, b = [value(mixing.get(f"{prefix}_{stage}_{side}", {}), "designflowrate") for side in range(2)]
            if not a or a <= 0 or a != b:
                raise ModelError(f"Unpaired mixing rates at {prefix}.")
            row[key] = a


def options(model):
    members = inventory(input_path(model, "source")[0])
    solver = input_path(model, "solver")[0]
    if [row["zone"] for row in inventory(solver)] != [row["zone"] for row in members]:
        raise ModelError("The bedroom inventory differs between seed and calibrated input.")
    flow_rates(solver, members)
    target = dict(name="全楼宿舍内玻璃门（外窗固定开启 50%）", object_id="whole-building-inner-door-v1",
                  scope="whole_building", members=members, count=len(members),
                  required_scenario={"scenario": "outage"}, exterior_open_fraction=.5,
                  basis="断电期间逐间控制内门附加双向换气。保留基础换气，复电后立即恢复原日程。")
    for level, (key, strategy) in enumerate(catalog().items()):
        item = candidate("natural_ventilation", target, "inner_door_policy", level, None, "策略编号")
        item["id"] = key
        item["parameter"].update(policy=strategy["name"], strategy=strategy)
        yield item


def program(room, strategy, sensors):
    """EMS operates on previous-step states, with interval-end CurrentTime."""
    control = strategy["control"]
    tag = room["zone"].replace("_", "")
    t, tb, w, wb = [name + tag for name in ("DTroom", "DTbal", "DWroom", "DWbal")]
    lines = []
    if control in ("temperature", "temperature_humidity", "enthalpy"):
        sensors[t], sensors[tb] = [room["zone"], TEMP], [room["balcony"], TEMP]
    if control in ("temperature_humidity", "enthalpy"):
        sensors[w], sensors[wb] = [room["zone"], HUMIDITY], [room["balcony"], HUMIDITY]
    if control == "enthalpy":
        # Moist-air enthalpy in J/kg dry air (EnergyPlus psychrometrics).
        lines = [f"SET Hroom = @HFnTdbW {t} {w}", f"SET Hbal = @HFnTdbW {tb} {wb}"]
        state = "(Hroom > Hbal)"
    elif control == "temperature":
        state = f"(({t} - {tb}) > {strategy['delta_c']})"
    elif control == "temperature_humidity":
        state = f"(({t} > {tb}) && ({w} > {wb}))"
    else:
        state = {"open": "1", "closed": "0", "night": "((CurrentTime <= 8) || (CurrentTime > 20))"}[control]
    a, b = "DoorIn" + tag, "DoorOut" + tag
    return [f"IF {GRID} < 0.5", *lines, f"SET DoorState = {state}",
            f"SET {a} = DoorState * {room['extra_m3_s']}", f"SET {b} = {a}",
            "ELSE", f"SET {a} = Null", f"SET {b} = Null", "ENDIF"]


def prepare(item):
    strategy = item["parameter"]["strategy"]
    sensors, actuators, programs = {GRID: [FRACTION, "Schedule Value"]}, {}, {}
    for room in item["target"]["members"]:
        tag = room["zone"].replace("_", "")
        prefix = "BalconyTransfer_" + room["zone"].removeprefix("TZ_")
        actuators["DoorIn" + tag] = prefix + "_1_1"
        actuators["DoorOut" + tag] = prefix + "_1_0"
        programs["DoorPolicy" + tag] = program(room, strategy, sensors)
    return dict(strategy=strategy, sensors=sensors, actuators=actuators, programs=programs,
                value=item["parameter"]["value"], members=item["target"]["members"])


def verify(before, after, prepared, receipt):
    rooms = inventory(after)
    if receipt.get("policy") != prepared["strategy"]["id"] or receipt.get("rooms") != len(rooms):
        raise ModelError("Door strategy receipt mismatch.")
    unchanged_bindings(surface_bindings(before), surface_bindings(after))
    objects = read_input(after)["objects"]
    osm = after.suffix.lower() == ".osm"
    if not osm:
        flow_rates(after, rooms)
        if any(any(row[k] != expected[k] for k in ("zone","base_m3_s","extra_m3_s"))
               for row, expected in zip(rooms, prepared["members"], strict=True)):
            raise ModelError("Changed calibrated airflow.")

    def flows(path):
        return {(o["type"], o["name"]): [f["value"] for f in o["fields"] if f["field"] != "Handle"]
                for o in read_input(path)["objects"] if o["type"].removeprefix("OS:") in
                ("ZoneMixing", "ZoneVentilation:WindandStackOpenArea", "ZoneVentilation:DesignFlowRate")}
    if flows(before) != flows(after):
        raise ModelError("Door strategy modified ventilation or mixing objects.")
    ems = {(o["type"].removeprefix("OS:"), o["name"]): o for o in objects}

    def check(kind, name, expected):
        obj = ems.get(("EnergyManagementSystem:" + kind, name), {})
        fields = [str(f["value"]).strip() for f in obj.get("fields", []) if f["value"] is not None
                  and f["field"].casefold() not in ("name", "handle")]
        if fields != expected:
            raise ModelError(f"Invalid {name}: {fields[:5]} expected {expected[:5]}")
    grid = POWER if any(o["name"] == POWER and o["type"].startswith("Schedule:") for o in objects) else FRACTION
    for name, pair in prepared["sensors"].items():
        check("Sensor", name, [grid, "Schedule Value"] if name == GRID else pair)
    for name, target in prepared["actuators"].items():
        check("Actuator", name, [target, "ZoneMixing", "Air Exchange Flow Rate"])
    for name, lines in prepared["programs"].items():
        check("Program", name, lines)
    check("ProgramCallingManager", "DoorDispatch", ["BeginZoneTimestepBeforeInitHeatBalance", *prepared["programs"]])
    return dict(target_count=len(rooms), value=prepared["value"], policy=receipt["policy"],
                exterior_open_fraction=.5, grid_signal=grid)


def diagnostics(members):
    outputs = [(FRACTION, "Schedule Value")]
    for row in members:
        for key in ("zone", "balcony"):
            outputs.extend((row[key], variable) for variable in (TEMP, HUMIDITY, MIXING))
        outputs.extend((row["zone"], variable) for variable in HEAT)
    return outputs
