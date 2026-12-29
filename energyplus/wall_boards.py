"""Research-only external wall insulation systems, SJG outdoor conductivity convention."""
from math import isfinite
from pathlib import Path

from .catalog import ModelError, read_json
from .insulation import FILMS, layer_r, properties

LIBRARY = Path(__file__).resolve().parents[1] / "configs/cases/wall_boards_v1.json"


SITE_LIMIT = ("仅限热工研究。深圳防高空坠物指引 5.4.1 禁用薄抹灰外墙外保温系统及仅通过粘结锚固方式固定的"
              "外墙保温装饰一体化系统。构造未模拟安装节点，不授权施工，须另核 A 级、抗风、防水与系统适配。")


def catalog():
    data = read_json(LIBRARY)
    entries = {}
    for spec in data["boards"]:
        for mm in data["thickness_mm"]:
            key = f"wall-{data['version']}-{spec['material_id']}-{mm}"
            board = dict(spec, id=key, method=data["method"], thickness_mm=mm,
                         conductivity_w_mk=round(spec["nominal_w_mk"]*spec["outdoor_factor"], 6))
            props = properties(board)
            if (key in entries or data["method"] != "insert_under_exterior_render"
                    or mm not in (40, 60, 80) or spec["material_id"] not in ("mw", "lam", "fg")
                    or not all(isfinite(x) and x > 0 for x in props.values())
                    or spec["outdoor_factor"] < 1
                    or not {spec["cp_source"], spec["detail"], "sjg", "correction"} <= data["sources"].keys()):
                raise ModelError("Invalid external insulation catalog.")
            mass = props["thickness"]*props["density"]
            entries[key] = dict(board, r_m2k_w=round(layer_r(props), 6), mass_kg_m2=round(mass, 4),
                                capacity_kj_m2k=round(mass*props["specificheat"]/1000, 4),
                                basis="SJG 45-2025 K.0.1、K.0.2 室外修正，比热代理。研究用，A级及系统适用性待检测。")
    return entries


def assembly(board, layers):
    fixed = FILMS + sum(layer_r(layer) for layer in layers)
    return dict(board, films_m2k_w=FILMS, baseline_u_est_w_m2k=round(1/fixed, 5),
                wall_u_est_w_m2k=round(1/(fixed+layer_r(properties(board))), 5))
