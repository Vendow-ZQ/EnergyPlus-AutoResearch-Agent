"""Discrete replacement assemblies. Nominal dry properties, not certified products."""
from pathlib import Path
from math import isfinite

from .catalog import ModelError, read_json
from .insulation import FILMS, FIELDS, FLUX, properties, layer_r, heat_flux_summary

LIBRARY = Path(__file__).resolve().parents[1] / "configs/cases/roof_boards_v1.json"


def catalog():
    data = read_json(LIBRARY)
    entries = {}
    for spec in data["boards"]:
        for mm in data["thickness_mm"]:
            key = f"roof-{data['version']}-{spec['material_id']}-{mm}"
            board = dict(spec, id=key, method=data["method"], thickness_mm=mm)
            props = properties(board)
            if (key in entries or data["method"] != "replace_same_layer"
                    or mm not in (50, 75, 100)
                    or not all(isfinite(x) and x > 0 for x in props.values())
                    or spec["detail"] not in data["sources"]):
                raise ModelError("Invalid roof board catalog.")
            board.update(r_m2k_w=round(layer_r(props), 6),
                         mass_kg_m2=round(props["density"]*props["thickness"], 4),
                         capacity_kj_m2k=round(props["density"]*props["thickness"]*props["specificheat"]/1000, 4),
                         basis=f"SJG 45-2025 K.0.1 + Buildings 13(12) 3074 Table 3 {spec['cp_row']} 比热代理；研究档位，非认证产品")
            entries[key] = board
    return entries


def assembly(board, layers, position):
    fixed = FILMS + sum(layer_r(p) for i, p in enumerate(layers) if i != position)
    return dict(board, films_m2k_w=FILMS,
                baseline_u_est_w_m2k=round(1/(fixed+layer_r(layers[position])), 5),
                roof_u_est_w_m2k=round(1/(fixed+layer_r(properties(board))), 5))


def validate(item):
    param = item["parameter"]
    board = param.get("board")
    approved = catalog().get(item["id"])
    if (not approved or not isinstance(board, dict) or param.get("unit") != "m"
            or param.get("name") != "thickness"
            or param["value"] != properties(approved)["thickness"]
            or any(board.get(k) != v for k, v in approved.items())):
        raise ModelError("Choose an intact registered roof board and thickness by ID.")
    return approved
