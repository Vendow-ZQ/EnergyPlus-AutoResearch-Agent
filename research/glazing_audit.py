"""Export all 27 design cells. Optionally join audited TY17 results by exact product."""
import argparse
import csv
import json
import sys
from pathlib import Path

from ..energyplus.glazing import PROPERTIES, factorial_grid, winter_products, parametric_grid


def export(stream, report=None):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["编号","目标U","目标SHGC","目标VT","目标光热比","玻璃层热阻","太阳透射下限","太阳透射上限",
                     "EP估算透射","EP估算吸收","EP估算反射","理想光谱必要条件","等效层检查","构造核验",
                     "参考记录ID","厂商","型号","构造","实际U","实际SHGC","实际VT","越界项","评级口径","出处","链接",
                     "B518窗平均透射功率 W","B518 SET超限度时 °C·h","相对原窗变化 %","IDF SHA256","SQL SHA256"])
    rows = winter_products()
    if report:
        cases = report["cases"]
        control = cases["baseline"]
        ref = control["SET"]["degree_hours_c_h"]
        writer.writerow(["原窗"]+[""]*17+[4.4,.5,.6]+[""]*4+[control["mean_solar_w"],ref,0,control["idf"],control["sql"]])
    for c in factorial_grid():
        u,s,v = c["target"]
        def distances(p):
            return [round(abs(p[k]-x)/t,10) for k,x,t in zip(PROPERTIES,c["target"],c["tolerance"],strict=True)]
        selected = c["representative"]
        p = selected or min(rows,key=lambda r:(sum(d*d for d in distances(r)), r["id"]))
        status = "无匹配，仅列近邻"
        if not c["equivalent_ok"]:
            status = "暂停，仅列近邻"
        elif selected:
            status = "构造有据，评级标准待核" if "not stated" in p["basis"] else "构造有据，安装待核"
        results = [""]*5
        if report and selected:
            result = cases[p["id"]]
            if result["product"] != p or result["count"] != 141:
                raise ValueError("Wrong product or scope")
            dh = result["SET"]["degree_hours_c_h"]
            results = [result["mean_solar_w"],dh,100*(dh/ref-1),result["idf"],result["sql"]]
        writer.writerow([c["cell"],u,s,v,round(v/s,3),c["resistance"],c["minimum"],c["maximum"],c["direct"],
                         c["absorbed"],c["reflected"],"通过" if c["energy_ok"] else "异常",
                         "通过" if c["equivalent_ok"] else "透射低于下限",status,p["id"],p["manufacturer"],p["name"],
                         p["assembly"],*(p[k] for k in PROPERTIES),
                         "/".join(k for k,d in zip(("U","SHGC","VT"),distances(p)) if d>1),
                         p["basis"],p["reference"],p["source"],*results])


def export_parametric(stream, report=None):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["编号","性能原型","用途","U W/(m²·K)","SHGC","VT","物理意义","等效直透比","光谱下限",
                     "光谱上限","等效吸收比","等效反射比","准入","B518 SET超限度时 °C·h"])
    cases = report["cases"] if report else {}
    if report and not any((r.get("product") or {}).get("kind") == "parametric" for r in cases.values()):
        raise ValueError("Use --legacy for historical product reports")
    for c in parametric_grid():
        p = c["glass"]
        result = cases.get(p["id"])
        if result and (not c["equivalent_ok"] or result["product"] != p or result["count"] != 141):
            raise ValueError("Mismatched TY17 glass or scope")
        writer.writerow([c["cell"], p["name"], p["role"], *c["target"], p["assembly"], c["direct"],
                         c["minimum"], c["maximum"], c["absorbed"], c["reflected"],
                         "可选" if c["equivalent_ok"] else "暂停：直透比低于光谱下限",
                         result["SET"]["degree_hours_c_h"] if result else ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",type=Path)
    parser.add_argument("--legacy", action="store_true", help="Export archived supplier matches")
    args = parser.parse_args()
    (export if args.legacy else export_parametric)(sys.stdout,json.loads(args.report.read_text()) if args.report else None)
