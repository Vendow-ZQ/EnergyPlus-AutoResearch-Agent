"""Select whole glazing products for a separate SET experiment without running the solver."""

import argparse
import json
from itertools import combinations, product
from math import dist, isfinite, prod
from pathlib import Path

from ..energyplus.catalog import ModelError, get_model, read_json
from ..energyplus.glazing import building_windows, representative_glazing, product_id

CATALOG = Path(__file__).resolve().parents[1] / "configs/cases/ty17_glazing_products.json"
SUMMER = CATALOG.with_name("ty17_glazing_summer.json")
PROPERTIES = ("shgc", "u_factor", "visible_transmittance")


def coordinates(row):
    values = tuple(row[k] for k in PROPERTIES)
    if (any(type(x) not in (int, float) or not isfinite(x) for x in values)
            or not 0 < values[0] <= 1 or values[1] <= 0 or not 0 <= values[2] <= 1):
        raise ModelError("Expected SHGC, U-factor and VT in consistent SI units.")
    return values


def representative_products(baseline, products, budget, min_vt, method="maximin"):
    """Choose typical products by coverage, or span extremes for sensitivity experiments."""
    if method not in ("typical", "maximin"):
        raise ModelError("Choose typical or maximin.")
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

    if method == "typical":
        # Greedy k-median on distinct configurations. The control is not a product.
        scaled = {p: scale(p) for p in by_point}
        nearest = {p: float("inf") for p in scaled}
        chosen = []
        while by_point and len(chosen) < budget:
            def loss(candidate):
                return sum(min(nearest[p], dist(scaled[candidate], scaled[p])) for p in sorted(scaled))

            point = min(by_point, key=lambda p: (loss(p), p))
            chosen.append(by_point.pop(point))
            for p in scaled:
                nearest[p] = min(nearest[p], dist(scaled[point], scaled[p]))
        return chosen

    anchors = [scale(control)]
    chosen = []
    while by_point and len(chosen) < budget:
        point = max(by_point, key=lambda p: (min(dist(scale(p), a) for a in anchors), by_point[p]["id"]))
        chosen.append(by_point.pop(point))
        anchors.append(scale(point))
    return chosen


def family_representatives(baseline, products, min_vt):
    """One observed medoid per eligible family, using catalog-only ranges."""
    groups = {}
    for row in products:
        if not row.get("family"):
            raise ModelError("Family selection requires a classified product catalog.")
        if coordinates(row)[2] >= min_vt:
            groups.setdefault(row["family"], []).append(row)
    if not groups or not 0 <= min_vt <= 1:
        raise ModelError("Check the VT floor and product catalog.")
    selected = []
    for rows in groups.values():
        points = {coordinates(row): row for row in rows if coordinates(row) != coordinates(baseline)}
        if not points:
            continue
        span = [max(c) - min(c) or 1 for c in zip(*points)]
        scaled = {p: tuple(x / w for x, w in zip(p, span)) for p in points}
        best = min(points, key=lambda p: (sum(dist(scaled[p], x) for x in scaled.values()), p))
        selected.append(points[best])
    if not selected:
        raise ModelError("Only the baseline remains.")
    return selected


def stratified_products(rows, budget, min_vt=0):
    """Maximize occupied equal-width strata, using only measured product coordinates."""
    if type(budget) is not int or budget < 2 or not 0 <= min_vt <= 1:
        raise ModelError("Use at least two strata and a VT floor in [0,1].")
    rows = sorted(rows, key=lambda r: r["id"])
    points = {coordinates(r): r for r in rows if coordinates(r)[2] >= min_vt}
    if len(points) < budget:
        raise ModelError("Fewer eligible distinct products than requested strata.")
    bounds = [(min(c), max(c)) for c in zip(*points)]
    scaled = {p: tuple((x-a)/(b-a or 1) for x,(a,b) in zip(p,bounds)) for p in points}
    bins = {p: tuple(min(int(round(x*budget, 12)), budget-1) for x in v) for p,v in scaled.items()}
    groups = [[p for p in points if bins[p][0] == i] for i in range(budget)]
    if any(not g for g in groups):
        raise ModelError("Empty SHGC stratum. Reduce the budget or expand the catalog.")
    if prod(map(len, groups)) > 250000:
        raise ModelError("Too many subsets for exhaustive screening. Narrow the catalog.")

    def score(sample):
        gaps = [b[0]-a[0] for a,b in zip(sample, sample[1:])]
        coverage = sum(len({bins[p][i] for p in sample}) for i in (1, 2))
        separation = min(dist(scaled[a],scaled[b]) for a,b in combinations(sample,2))
        return coverage, round(min(gaps), 10), round(separation, 10)

    selected = max(product(*groups), key=score)
    return [points[p] for p in selected], {
        name: dict(bounds=bounds[i], occupied=len({bins[p][i] for p in selected}),
                   available=len({bins[p][i] for p in points}))
        for i,name in enumerate(PROPERTIES)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path)
    size = parser.add_mutually_exclusive_group(required=True)
    size.add_argument("--budget", type=int)
    size.add_argument("--one-per-family", action="store_true", help="Select medoids from the summer catalog")
    parser.add_argument("--min-vt", type=float, required=True)
    parser.add_argument("--method", choices=("typical", "maximin", "stratified"), default="maximin")
    args = parser.parse_args()
    if args.catalog or args.one_per_family:
        catalog = read_json(args.catalog or SUMMER)
    else:
        catalog = {"model_id": "taoyuan_11a_b_l0", "revision": "taoyuan_20261217_031115",
                   "products": representative_glazing(),
                   "source": "configs/cases/glazing_parametric.json",
                   "basis": "Parametric equivalent systems. No product matching."}
    model = get_model(catalog["model_id"], catalog["revision"])
    windows = building_windows(model)
    if len({coordinates(w["glazing"]) for w in windows}) != 1:
        raise ModelError("A single uniform exterior glazing baseline is required for this design.")
    baseline = windows[0]["glazing"]
    coverage = None
    if args.method == "stratified":
        if args.one_per_family:
            parser.error("Select --budget for stratified sampling.")
        rows = [r for r in catalog["products"] if coordinates(r) != coordinates(baseline)]
        selected, coverage = stratified_products(rows, args.budget, args.min_vt)
        method = "stratified"
    elif args.one_per_family:
        selected = family_representatives(baseline, catalog["products"], args.min_vt)
        method = "family_medoid"
    else:
        selected = representative_products(baseline, catalog["products"], args.budget, args.min_vt, args.method)
        method = "greedy_k_median" if args.method == "typical" else "normalized_maximin"
    order = {}
    if not args.catalog and not args.one_per_family:
        order = {"manual_order": [product_id(p) for p in selected]}
    print(json.dumps({**order, "model_id": catalog["model_id"], "revision": catalog["revision"],
                      "window_count": len(windows), "control": baseline, "source": catalog["source"],
                      "basis": catalog["basis"], "budget": args.budget, "min_vt": args.min_vt,
                      "method": method,
                      "status": "proposal_only",
                      "products": selected, "coverage": coverage}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
