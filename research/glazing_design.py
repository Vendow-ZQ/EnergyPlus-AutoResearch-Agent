"""Select whole glazing products for a separate SET experiment without running the solver."""

import argparse
import json
from math import dist, isfinite
from pathlib import Path

from ..energyplus.catalog import ModelError, get_model, read_json
from ..energyplus.glazing import building_windows

CATALOG = Path(__file__).resolve().parents[1] / "configs/cases/ty17_glazing_products.json"
PROPERTIES = ("shgc", "u_factor", "visible_transmittance")


def coordinates(row):
    values = tuple(row[k] for k in PROPERTIES)
    if (any(type(x) not in (int, float) or not isfinite(x) for x in values)
            or not 0 < values[0] <= 1 or values[1] <= 0 or not 0 <= values[2] <= 1):
        raise ModelError("Expected SHGC, U-factor and VT in consistent SI units.")
    return values


def representative_products(baseline, products, budget, min_vt):
    """Greedy maximin on normalized attributes, including the unchanged control as an anchor."""
    if not 0 <= min_vt <= 1 or type(budget) is not int or budget < 1:
        raise ModelError("Specify a positive intervention budget and a VT floor in [0, 1].")
    control = coordinates(baseline)
    by_point = {}
    seen = set()
    for product in products:
        point = coordinates(product)
        if not product["id"] or product["id"] in seen:
            raise ModelError("Expected a distinct product ID.")
        seen.add(product["id"])
        if point != control and point[2] >= min_vt:
            by_point.setdefault(point, product)
    if not by_point:
        raise ModelError("No distinct products meet the VT floor.")
    span = [max(column) - min(column) or 1 for column in zip(control, *by_point)]

    def scale(point):
        return tuple((x - origin) / width for x, origin, width in zip(point, control, span))

    anchors = [scale(control)]
    chosen = []
    while by_point and len(chosen) < budget:
        point = max(by_point, key=lambda p: (min(dist(scale(p), a) for a in anchors), by_point[p]["id"]))
        chosen.append(by_point.pop(point))
        anchors.append(scale(point))
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--min-vt", type=float, required=True)
    args = parser.parse_args()
    catalog = read_json(args.catalog)
    model = get_model(catalog["model_id"], catalog["revision"])
    windows = building_windows(model)
    if len({coordinates(w["glazing"]) for w in windows}) != 1:
        raise ModelError("A single uniform exterior glazing baseline is required for this design.")
    baseline = windows[0]["glazing"]
    selected = representative_products(baseline, catalog["products"], args.budget, args.min_vt)
    print(json.dumps({"model_id": catalog["model_id"], "revision": catalog["revision"],
                      "window_count": len(windows), "control": baseline, "source": catalog["source"],
                      "basis": catalog["basis"], "budget": args.budget, "min_vt": args.min_vt,
                      "method": "normalized_maximin", "status": "proposal_only",
                      "products": selected}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
