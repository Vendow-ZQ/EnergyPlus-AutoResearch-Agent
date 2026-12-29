"""Prepare or verify matched R6 shading cases. Solve each minute/in.idf with native EnergyPlus."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.inner_balcony import inventory
from agent.energyplus.inspection import input_path
from agent.energyplus.measures import implementation
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import MEASURE, adapter_digest, audit_simulation, configure_scenario, diagnostic_conditions
from agent.energyplus.window_shading import VARIABLES
from agent.metrics.energyplus_sql import open_outputs, output_series_many
from agent.metrics.resilience import score_resilience
from agent.research.design_space import discover
from agent.tests.integration.verify_r6_controls import trim, ZONE
from agent.workspace import fingerprint

PANELS = [k+"_F05_B518" for k in ("OverlapLeft", "Aperture", "OverlapRight")]


def setup(root, option, model):
    case = root / (option or "base")
    outputs = [[p,v] for p in PANELS for v in VARIABLES]
    spec = dict(scenario="outage",outage_date="2026-08-09",start_hour=0,outage_hours=24,zones=[ZONE],
                adapter_sha256=adapter_digest(MEASURE.parent,24),
                **diagnostic_conditions(dict(diagnostic_outputs=outputs)))
    shutil.copytree(model.folder,case)
    osw = case/model.entry.name
    source = input_path(model,"source")[0]
    result = dict(spec=spec,source=fingerprint(source),weather=fingerprint(case/json.loads(osw.read_text())["weather_file"]))
    if option:
        items,_ = discover(model,spec,only="window_shading")
        item, = [o for o in items if o["id"] == option]
        impl = implementation("window_shading")
        prepared = impl.prepare(model,item,legacy=False)
        target = case/source.relative_to(model.folder)
        receipt = impl.apply(target,prepared)
        result["osm"] = impl.verify(source,target,prepared,receipt)["target_count"]
        result.update(option=option,receipt=receipt,parameter=item["parameter"])
    configure_scenario(osw,case,spec)
    with (case/"translate.log").open("w") as log:
        subprocess.run([resolve_openstudio(),"run","-m","-w",osw],cwd=case,stdout=log,stderr=subprocess.STDOUT,check=True)
    run = case/"minute"
    run.mkdir()
    actual = run/"in.idf"
    text = trim((case/"run/in.idf").read_text(),spec)
    if text.count("ShadowCalculation,") != 1 or "PixelCounting" not in text:
        raise ModelError("Missing pixel solver.")
    actual.write_text(text)
    inventory(actual)
    result["idf_sha256"] = fingerprint(actual)
    if option:
        checked = impl.verify(root/"base/minute/in.idf",actual,prepared,receipt)
        result.update(coverage=checked["target_count"],surfaces=len(checked["shades"]))
    (case/"input.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(case,result.get("coverage"),result.get("surfaces"))


def verify(root, option):
    if not option:
        raise ModelError("Specify a shade option for a matched pair.")
    rows = {}
    series_by_case = {}
    for name in ("base",option):
        case = root/name
        run = case/"minute"
        data = json.loads((case/"input.json").read_text())
        spec = data["spec"]
        if (data["idf_sha256"] != fingerprint(run/"in.idf") or spec.get("shadow") != "PixelCounting512"
                or data["weather"] != fingerprint(next((case/"inputs").glob("*.epw")))):
            raise ModelError("Changed inputs or algorithm.")
        row = {k:v for k,v in data.items() if k != "receipt"}
        row["audit"] = audit_simulation(run,spec)
        t0,t1,t2 = outage_window(spec)
        with open_outputs(run/"eplusout.sql") as db:
            row["SET"] = score_resilience(db,[ZONE],t0,t1,t2,"outage")["zones"][ZONE]["SET"]
            series = output_series_many(db,[(v,p,u) for p in PANELS for v,u in zip(VARIABLES,("","W"))],window=(t0,t1))
        series_by_case[name] = series
        panels = row["panels"] = {}
        for (v,p,_),(_,values,step) in series.items():
            if len(values) != 1440 or step != 1:
                raise ModelError("Expected minute outputs.")
            panels.setdefault(p,{})[v] = sum(values)/len(values)
        row["transmitted_kwh"] = sum(p[VARIABLES[1]] for p in panels.values())*24/1000
        rows[name] = row
    if any(rows["base"][k] != rows[option][k] for k in ("spec","source","weather")):
        raise ModelError("Unmatched baseline.")
    model = get_model("taoyuan_11a_b_l0","taoyuan_20261227_r6")
    items,_ = discover(model,spec,only="window_shading")
    item, = [o for o in items if o["id"] == option]
    if data["parameter"] != item["parameter"] or data["option"] != option:
        raise ModelError("Shading assembly was changed.")
    impl = implementation("window_shading")
    prepared = impl.prepare(model,item,legacy=False)
    for path in (Path("minute/in.idf"),input_path(model,"source")[0].relative_to(model.folder)):
        checked = impl.verify(root/"base"/path,root/option/path,prepared,data["receipt"])
        if checked["shade"] != item["parameter"]["shade"] or checked["target_count"] != data["coverage"]:
            raise ModelError("Incomplete exterior shading coverage.")
    measurements = []
    for key,(times,left,_) in series_by_case["base"].items():
        variable,panel,_ = key
        other,right,_ = series_by_case[option][key]
        if times != other:
            raise ModelError("Solar outputs used different time axes.")
        measurements.append(dict(key=panel,variable=variable,status="measured",
                                 baseline=dict(mean=sum(left)/len(left)),candidate=dict(mean=sum(right)/len(right)),
                                 changed_hours=sum(abs(a-b)>1e-8 for a,b in zip(left,right))/60))
    rows[option]["response"] = impl.audit_diagnostics({"outputs":measurements},item)
    (root/(option+".json")).write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    for name,row in rows.items():
        print(name,row["transmitted_kwh"],row["SET"]["degree_hours_c_h"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--option")
    parser.add_argument("--verify-only",action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        verify(args.root.resolve(),args.option)
    else:
        setup(args.root.resolve(),args.option,get_model("taoyuan_11a_b_l0","taoyuan_20261227_r6"))
