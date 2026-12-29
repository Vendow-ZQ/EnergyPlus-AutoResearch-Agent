"""End-to-end fixed-shade regression on registered weather and native timesteps."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import shutil
import subprocess

from agent.energyplus.catalog import get_model, ModelError
from agent.energyplus.inspection import input_path
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus.run_results import outage_window
from agent.energyplus.scenario_runs import MEASURE, adapter_digest, audit_simulation, configure_scenario, diagnostic_conditions
from agent.energyplus import window_shading as impl
from agent.metrics.energyplus_sql import open_outputs, output_series_many
from agent.metrics.resilience import score_resilience
from agent.workspace import fingerprint

# Fixtures specify only the evaluation zone, never the scope of the intervention.
CASES = {
    'r4': ('liyuan_2_tower','liyuan_20261227_r4','2023-08-09','TZ_F09_R03'),
    'r6': ('taoyuan_11a_b_l0','taoyuan_20261227_r6','2026-08-09','TZ_F05_B518'),
    'r5': ('taoyuan_11a_b_l0','taoyuan_20261227_r5','2026-08-09','TZ_F05_B518'),
}


def report_hourly(text):
    # Solar summaries for every surface. Grid, cooling and SET retain native timestep.
    def hourly(match):
        block = match.group()
        if any(v in block for v in impl.VARIABLES) and re.match(r"Output:Variable,\s*\*,",block):
            return block.replace("Timestep;", "Hourly;")
        return block
    return re.sub(r"(?m)^Output:Variable,[^;]*;",hourly,text)


def translate(root, key, item=None):
    mid,rev,day,zone = CASES[key]
    model = get_model(mid,rev)
    case = root/key/(item['id'] if item else 'base')
    if (case/'ready.json').exists():
        return
    spec = dict(scenario='outage',outage_date=day,start_hour=0,outage_hours=24,zones=[zone],
                adapter_sha256=adapter_digest(MEASURE.parent,24),
                **diagnostic_conditions(dict(diagnostic_outputs=[['*',v] for v in impl.VARIABLES])))
    shutil.copytree(model.folder,case)
    osw = case/model.entry.name
    seed = input_path(model,'source')[0]
    weather = case/json.loads(osw.read_text())['weather_file']
    data = dict(spec=spec,weather=fingerprint(weather),epw=str(weather.relative_to(case)),source=fingerprint(seed))
    if item:
        prepared = impl.prepare(model,item,legacy=False)
        edited = case/seed.relative_to(model.folder)
        receipt = impl.apply(edited,prepared)
        data.update(option=item['id'], parameter=item['parameter'],receipt=receipt,
                    openings=item['target']['opening_count'])
        (case/'operation.json').write_text(json.dumps(prepared))
    configure_scenario(osw,case,spec)
    with (case/'translate.log').open('w') as log:
        subprocess.run([resolve_openstudio(),'run','-m','-w',osw],cwd=case,stdout=log,stderr=subprocess.STDOUT,check=True)
    text = (case/'run/in.idf').read_text()
    start,_,end = outage_window(spec)
    first,last = start-timedelta(days=14),end-timedelta(minutes=1)
    period = f"RunPeriod,Matrix,{first.month},{first.day},{first.year},{last.month},{last.day},{last.year},{first:%A},No,No,No,Yes,Yes;"
    text,n = re.subn(r'(?m)^RunPeriod,[^;]*;',period,text)
    if n!=1 or 'PixelCounting' not in text:
        raise ModelError("Invalid weather period or shading method")
    run = case/'simulation'
    run.mkdir()
    actual = run/'in.idf'
    actual.write_text(report_hourly(text))
    data['idf'] = fingerprint(actual)
    (case/'ready.tmp').write_text(json.dumps(data))
    (case/'ready.tmp').rename(case/'ready.json')
    print('translated',case,flush=True)


def generate(root,key):
    from agent.research.design_space import discover
    model = get_model(*CASES[key][:2])
    items,_ = discover(model,dict(scenario="outage",outage_date=CASES[key][2],start_hour=0,outage_hours=24),only='window_shading')
    if len(items)!=9:
        raise ModelError("Missing shade choices")
    print(key,[(k,items[0]['target'][k]) for k in ('count','opening_count','existing_plates')],flush=True)
    for item in items:
        translate(root,key,item)


def read(path):
    return json.loads(path.read_text())


def audit(root,key,name):
    from agent.energyplus.glazing import exterior_windows
    mid,rev,day,zone = CASES[key]
    model = get_model(mid,rev)
    seed = input_path(model,"source")[0]
    rel = seed.relative_to(model.folder)
    folder = root/key/name
    base = root/key/"base"
    data = read(folder/"ready.json")
    control = read(base/"ready.json")
    spec = data["spec"]
    run = folder/"simulation"
    actual = run/"in.idf"
    if (any(data[k]!=control[k] for k in ("spec","source","weather","epw"))
            or data["source"] != fingerprint(seed) or fingerprint(base/rel)!=data["source"]
            or fingerprint(folder/data["epw"])!=data["weather"] or fingerprint(actual)!=data["idf"]
            or spec["zones"] != [zone] or spec["outage_date"]!=day or spec["shadow"]!="PixelCounting512"):
        raise ModelError("Unmatched inputs")
    report = dict(model=rev,case=name,zone=zone,day=day,source=data["source"],weather=data["weather"],
                  idf=data["idf"],sql=fingerprint(run/"eplusout.sql"),shadow=spec["shadow"])
    if name != "base":
        prepared = read(folder/"operation.json")
        coverage = {}
        for view,relative in (("source",rel),("solver",Path("simulation/in.idf"))):
            result = impl.verify(base/relative,folder/relative,prepared,data["receipt"])
            coverage[view] = dict(panels=result["target_count"],plates=len(result["shades"]))
        if coverage["source"]!=coverage["solver"]:
            raise ModelError("Source/solver coverage mismatch")
        report.update(coverage=coverage,openings=data["openings"],shape=data["parameter"]["shade"],
                      resized=sum(bool(r.get('replace')) for r in prepared['windows']))
    report["audit"] = audit_simulation(run,spec)
    start,end,restore = outage_window(spec)
    names = sorted(w["name"] for w in exterior_windows(actual))
    if not names or len(set(names)) != len(names):
        raise ModelError("No unique exterior inventory")
    with open_outputs(run/"eplusout.sql") as db:
        score = score_resilience(db,[zone],start,end,restore,"outage")["zones"][zone]["SET"]
        readings = output_series_many(db,[(v,n,u) for n in names for v,u in zip(impl.VARIABLES,("","W"))],
                                      frequency="Hourly",window=(start,end))
    panels = {}
    for (v,n,u),(times,samples,step) in readings.items():
        if len(times)!=24 or step!=60:
            raise ModelError("Missing hourly shading output")
        panels.setdefault(n,{})["solar_kwh" if u else "sunlit_fraction"] = sum(samples)/(1000 if u else 24)
    report.update(SET=score,panels=panels,solar_kwh=sum(r["solar_kwh"] for r in panels.values()))
    if name!="base":
        baseline = read(base/"audit.json")
        if set(panels)!=set(baseline["panels"]) or report['coverage']['solver']['panels']!=len(panels):
            raise ModelError("Solar diagnostics did not cover the exterior census")
        report["changed_panels"] = sum(any(abs(r[k]-baseline["panels"][n][k])>1e-8 for k in r)
                                       for n,r in panels.items())
        report["delta_SET"] = score["degree_hours_c_h"]-baseline["SET"]["degree_hours_c_h"]
        report["solar_reduction_pct"] = 100*(1-report["solar_kwh"]/baseline["solar_kwh"])
    (folder/"audit.tmp").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    (folder/"audit.tmp").rename(folder/"audit.json")
    print(key,name,len(panels),report.get("changed_panels"),score["degree_hours_c_h"],flush=True)


def monitor(root,key):
    from time import sleep, monotonic
    deadline = monotonic()+10800
    while monotonic()<deadline:
        if (root/key/"base/audit.json").exists():
            if len(list((root/key).glob("*/audit.json")))==10:
                return
            names = sorted(p.parent.parent.name for p in (root/key).glob("shade-*/simulation/eplusout.end"))
        else:
            names = ["base"]
        for name in names:
            case = root/key/name
            if (case/"simulation/eplusout.end").is_file() and not (case/"audit.json").exists():
                audit(root,key,name)
        sleep(10)
    raise TimeoutError(key)


def summarize(root):
    """Require a complete, matched and hash-checked matrix before publishing."""
    import csv
    from .solve_shade_matrix import EXE
    from agent.energyplus.exterior_shade import LIBRARY
    config = read(LIBRARY)
    ids = [f"shade-{config['version']}-{form['id']}-{round(d*1000)}"
           for form in config["forms"] for d in config["depths_m"]]
    if len(set(ids)) != 9:
        raise ModelError("Expected three forms and three depths")
    rows = []
    for key in CASES:
        base = read(root/key/"base/audit.json")
        tool = read(root/key/"tool.json") if (root/key/"tool.json").exists() else None
        if tool and {r["option_id"] for r in tool["choices"]} != set(ids):
            raise ModelError("Tool and matrix choice IDs differ")
        counts = read(root/key/ids[0]/"audit.json")["openings"]
        for name in ["base", *ids]:
            folder = root/key/name
            record = read(folder/"audit.json")
            ready = read(folder/"ready.json")
            run = folder/"simulation"
            if (record["case"] != name or any(record[k]!=base[k] for k in ("model","zone","day","weather","source","shadow"))
                    or record["idf"]!=fingerprint(run/"in.idf") or record["sql"]!=fingerprint(run/"eplusout.sql")
                    or ready["spec"] != read(root/key/"base/ready.json")["spec"]
                    or set(record["panels"]) != set(base["panels"])):
                raise ModelError(f"Inconsistent evidence at {folder}")
            if (record.get("openings",counts) != counts or (tool and (
                    tool["target"]["count"]!=len(record["panels"]) or tool["target"]["opening_count"]!=counts))
                    or not record["audit"]["grid_schedule_verified"]
                    or record["audit"]["outage_intervals"]*record["audit"]["interval_minutes"]!=1440
                    or record["audit"]["event_max_facility_electricity_j_per_interval"]>1e-6):
                raise ModelError(f"Invalid coverage or outage audit at {folder}")
            status = (run/"eplusout.end").read_text()
            if not re.search(r"(?<!\d)0 Severe Errors",status):
                raise ModelError(f"Solver failure at {folder}")
            shape = record.get("shape",{})
            plates = shape.get("surfaces",0)
            if name!="base":
                expected = len(record["panels"])*shape["top"] + 2*record["openings"]*shape["sides"]
                if (expected != plates or record["coverage"]["solver"]["plates"] != plates
                        or record["coverage"]["source"] != record["coverage"]["solver"]
                        or name!=f"shade-{config['version']}-{shape['id']}-{round(shape['depth_m']*1000)}"):
                    raise ModelError(f"Coverage mismatch at {folder}")
            rows.append(dict(model=record["model"], day=record["day"],zone=record["zone"],case=name,
                             form=shape.get("name","基准"),depth_m=shape.get("depth_m",""),
                             timestep_min=record["audit"]["interval_minutes"],windows=len(record["panels"]),
                             openings=counts,plates=plates,resized=record.get("resized",0),
                             added=plates-record.get("resized",0),changed=record.get("changed_panels",0),
                             transmitted_kWh=record["solar_kwh"],reduction_pct=record.get("solar_reduction_pct",0),
                             SET_degree_hours=record["SET"]["degree_hours_c_h"],delta_SET=record.get("delta_SET",0),
                             warnings=int(re.search(r"(\d+) Warning",status)[1]),severe=0,
                             outage_max_J=record["audit"]["event_max_facility_electricity_j_per_interval"],
                             evidence=f"{key}/{name}/audit.json"))
    with (root/"results.csv").open("w",encoding="utf-8-sig",newline="") as output:
        writer = csv.DictWriter(output,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (root/"summary.json").write_text(json.dumps(dict(solver_sha256=fingerprint(EXE),rows=rows),
                                                 ensure_ascii=False,indent=2))
    report = ["# 外遮阳逐案验收", "",
              "共三组独立配对，每组含一个原模型基准和九个整栋改造方案。各用原模型天气，8 月 9 日零点停电 24 小时，前运行 14 天、恢复 72 小时。阴影算法为 PixelCounting 512。", "",
              "SET 超过 30 °C 的度时仅统计所列卧室，变化量为候选减基准，负值表示热暴露减少。透射降幅基于全部建模外窗的逐时透射功率之和，未展开代表层倍率。各模型只与自己的基准比较。", "",
              "挑出为改造后总深度。只调整选中方向，保留其他既有板件。板件调整数按几何匹配计，窗面响应数按受晒率日均值或透射日累计量变化计。覆盖由窗面清单和板件几何回读判定。", ""]
    for key in CASES:
        group = [r for r in rows if r["model"]==CASES[key][1]]
        first = group[0]
        report += [f"## {first['model']}", "",
                   f"{first['day']} · {first['zone']} · 步长 {first['timestep_min']} 分钟 · {first['openings']} 个窗洞 · {first['windows']} 个窗面", "",
                   "| 方案与证据 | 挑出 m | 新增板 | 调整板 | 响应窗面 | 透射 kWh | 透射降幅 | SET °C·h | 变化 °C·h |",
                   "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for r in group:
            report.append(f"| [{r['form']}]({r['evidence']}) | {r['depth_m']} | {r['added']} | {r['resized']} | "
                          f"{r['changed']} | {r['transmitted_kWh']:.2f} | {r['reduction_pct']:.2f}% | "
                          f"{r['SET_degree_hours']:.3f} | {r['delta_SET']:+.3f} |")
        report.append("")
    report += ["所有列出的求解均通过断电和覆盖核验。各案警告数及审计路径见 [CSV 明细](results.csv)。本试验未模拟遮阳板对风压和通风阻力的影响，也未评价结构和安装可行性。"]
    (root/"验收.md").write_text("\n".join(report)+"\n")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("build","audit","report"))
    parser.add_argument("--model",choices=CASES)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]/"workbench/shade-matrix"
    if args.action == "report":
        summarize(root)
    else:
        for key in ([args.model] if args.model else CASES):
            if args.action == "build":
                translate(root,key)
                generate(root,key)
            else:
                monitor(root,key)
