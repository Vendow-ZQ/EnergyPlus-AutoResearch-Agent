"""R6 paired outage run. Limit RunPeriod to the established lead-in and recovery window."""
import argparse
import json
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.inner_balcony import inventory
from agent.energyplus.door_controls import diagnostics
from agent.metrics.door_verification import audit_doors
from agent.energyplus.inspection import input_path
from agent.energyplus.measures import implementation
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import MEASURE, adapter_digest, audit_simulation, configure_scenario, diagnostic_conditions
from agent.metrics.energyplus_sql import open_outputs
from agent.metrics.resilience import score_resilience
from agent.research.design_space import discover
from agent.workspace import fingerprint

ZONE = "TZ_F05_B518"
ROOMS = [ZONE, "TZ_F01_B501"]
OUTPUTS = [list(pair) for pair in diagnostics([dict(zone=z, balcony=z+"_Balcony") for z in ROOMS])]


def trim(text, spec):
    start, _, end = outage_window(spec)
    first, last = start - timedelta(days=14), end - timedelta(minutes=1)
    period = f"RunPeriod,R6,{first.month},{first.day},{first.year},{last.month},{last.day},{last.year},{first:%A},No,No,No,Yes,Yes;"
    text, count = re.subn(r"(?m)^RunPeriod,[^;]*;", period, text)
    if count != 1 or not re.search(r"Timestep,\s*60;", text):
        raise ModelError("Expected a single one-minute weather period.")
    return text


def verify_pair(root, option, model, base_name):
    base = root / base_name
    case = root / option
    data = []
    for folder in (base, case):
        result = json.loads((folder/"input.json").read_text())
        run = folder/"minute"
        if result["idf_sha256"] != fingerprint(run/"in.idf"):
            raise ModelError("Changed simulation input.")
        result["audit"] = audit_simulation(run, result["spec"])
        with open_outputs(run/"eplusout.sql") as db:
            result["SET"] = score_resilience(db,[ZONE],*outage_window(result["spec"]),"outage")["zones"][ZONE]["SET"]
        data.append(result)
    before, after = data
    if any(before[k] != after[k] for k in ("model","weather","source","spec")) or before.get("option"):
        raise ModelError("Mismatched baseline or event settings.")
    spec = after["spec"]
    options, _ = discover(model, spec, only="natural_ventilation")
    item, = [o for o in options if o["id"] == option]
    impl = implementation(item["type"])
    prepared = impl.prepare(model,item,legacy=False)
    if prepared != json.loads((case/"operation.json").read_text())[0]:
        raise ModelError("Changed door policy.")
    seed = input_path(model, "source")[0].relative_to(model.folder)
    if fingerprint(base/seed) != before["source"] or fingerprint(model.folder/seed) != before["source"]:
        raise ModelError("Changed baseline.")
    report = dict(option=option, baseline=base_name, spec=spec, weather=before["weather"],
                  osm=impl.verify(base/seed,case/seed,prepared,after["receipt"]),
                  submitted=impl.verify(base/"minute/in.idf",case/"minute/in.idf",prepared,after["receipt"]),
                  audits=[r["audit"] for r in data], idf_sha256=[r["idf_sha256"] for r in data],
                  SET_degree_hours=[r["SET"]["degree_hours_c_h"] for r in data])
    report["controls"] = audit_doors(base/"minute/eplusout.sql",case/"minute/eplusout.sql",item,
                                     spec["diagnostic_outputs"],outage_window(spec))
    (case/"paired.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(report["SET_degree_hours"],report["controls"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--option")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--baseline", choices=["base","base-current"], default="base")
    parser.add_argument("--day", default="2026-08-09")
    parser.add_argument("--hour", type=int, default=0, choices=[0,12])
    parser.add_argument("--hours", type=int, default=24, choices=[24,48,72,168])
    args = parser.parse_args()
    model = get_model("taoyuan_11a_b_l0", "taoyuan_20261227_r6")
    root = args.folder.resolve()
    if args.verify_only:
        if not args.option:
            parser.error("Verification needs --option and a matched baseline.")
        return verify_pair(root,args.option,model,args.baseline)
    case = root / (args.option or args.baseline)
    spec = dict(scenario="outage", outage_date=args.day, start_hour=args.hour, outage_hours=args.hours,
                zones=[ZONE], adapter_sha256=adapter_digest(MEASURE.parent, args.hours),
                **diagnostic_conditions(dict(diagnostic_outputs=OUTPUTS)))
    cli = resolve_openstudio()
    shutil.copytree(model.folder, case)
    workflow = case / model.entry.name
    weather = case / json.loads(workflow.read_text())["weather_file"]
    seed = input_path(model, "source")[0]
    result = dict(model=model.describe(), weather=fingerprint(weather), source=fingerprint(seed), spec=spec)
    if args.option:
        options, _ = discover(model, spec, only="natural_ventilation")
        item, = [o for o in options if o["id"] == args.option]
        impl = implementation(item["type"])
        prepared = impl.prepare(model,item,legacy=False)
        edited = case / seed.relative_to(model.folder)
        receipt = impl.apply(edited,prepared)
        result.update(option=item["id"], parameter=item["parameter"], receipt=receipt)
        (case/"operation.json").write_text(json.dumps([prepared,receipt]))
        result["osm"] = impl.verify(seed,edited,prepared,receipt)
    configure_scenario(workflow, case, spec)
    with (case/"translate.log").open("w") as log:
        subprocess.run([cli,"run","-m","-w",workflow],cwd=case,stdout=log,stderr=subprocess.STDOUT,check=True)
    run = case/"minute"
    run.mkdir()
    actual = run/"in.idf"
    actual.write_text(trim((case/"run/in.idf").read_text(),spec))
    result["idf_sha256"] = fingerprint(actual)
    (case/"input.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(case,"solving",flush=True)
    with (run/"solve.log").open("w") as log:
        subprocess.run([cli.parent.parent/"EnergyPlus/energyplus","-w",weather,"in.idf"],cwd=run,
                       stdout=log,stderr=subprocess.STDOUT,check=True)
    result["audit"] = audit_simulation(run,spec)
    inventory(actual)
    if args.option:
        result["idf"] = impl.verify(root/args.baseline/"minute/in.idf",actual,prepared,receipt)
    with open_outputs(run/"eplusout.sql") as db:
        result["SET"] = score_resilience(db,[ZONE],*outage_window(spec),"outage")["zones"][ZONE]["SET"]
    (case/"results.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(result["SET"]["degree_hours_c_h"])


if __name__ == "__main__":
    main()
