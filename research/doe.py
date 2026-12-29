"""Deterministic sampling over frozen finite levels. Never reads outcomes or submits work."""
from collections import Counter
from itertools import product
from math import prod
from random import Random

from ..energyplus.building_scope import grouped
from ..energyplus.catalog import ModelError

NATIVE = ("window_glazing", "roof_insulation")


def discrete_lhs(shape, n, seed):
    """Stratify the unit cube, then project onto ordered levels. Retain unique rows only."""
    if n < 1 or not shape or min(shape) < 1 or n > prod(shape):
        raise ModelError("Insufficient discrete levels for that budget.")
    rng = Random(seed)
    # Avoid promising a Latin design if projection causes duplicates.
    best = None
    for _ in range(128):
        columns = []
        for levels in shape:
            col = [int((i + rng.random()) * levels / n) for i in range(n)]
            rng.shuffle(col)
            columns.append(col)
        rows = list(zip(*columns, strict=True))
        if len(set(rows)) < n:
            continue
        score = sum(sum(v*v for v in Counter(col).values()) for col in columns)
        if best is None or score < best[0]:
            best = (score, rows)
    if best is None:
        raise ModelError("Projection duplicated designs. Reduce n or request a full factorial.")
    return best[1]


def design(options, factors, method, budget, seed):
    if not factors or len(set(factors)) != len(factors):
        raise ModelError("Choose distinct factors.")
    axes = {}
    for factor in factors:
        items = [o for o in options if o["type"] == factor and grouped(o)]
        if not items:
            raise ModelError("Factor unavailable in the selected scope: "+factor)
        p = items[0]["parameter"]
        if any((o["target"]["object_id"], o["parameter"]["name"], o["parameter"]["unit"]) !=
               (items[0]["target"]["object_id"], p["name"], p["unit"]) for o in items):
            raise ModelError("Multiple axes per factor require an explicit mapping.")
        baseline = dict(id=None, value=p["baseline"], role="unchanged")
        if "baseline_max" in p:
            baseline.update(value=None, range=[p["baseline"], p["baseline_max"]])
        levels = [dict(id=o["id"], value=o["parameter"]["value"]) for o in items]
        for level, item in zip(levels, items):
            for key in ("shade", "strategy"):
                if key in item["parameter"]:
                    level[key] = item["parameter"][key]
            if "board" in item["parameter"]:
                level["board"] = item["parameter"]["board"]
            if "product" in item["parameter"]:
                level["product"] = item["parameter"]["product"]
        if len({(r["value"], r.get("product", r.get("board", r.get("shade", {}))).get("id")) for r in levels}) != len(levels):
            raise ModelError("Ambiguous level.")
        levels.append(baseline)
        levels.sort(key=lambda r: (r["value"] is not None, r["value"]))
        axes[factor] = dict(unit=p["unit"], parameter=p["name"], levels=levels)
    shape = [len(axis["levels"]) for axis in axes.values()]
    count = prod(shape)
    if not 1 <= budget <= 128 or budget > count:
        raise ModelError(f"Budget must be between 1 and {min(count,128)} including controls.")
    if method == "factorial":
        if budget != count:
            raise ModelError(f"Factorial requires {count} rows including the baseline.")
        rows = list(product(*(range(n) for n in shape)))
    elif method == "lhs":
        rows = discrete_lhs(shape, budget, seed)
    elif method == "random":
        rows = []
        for i in Random(seed).sample(range(count), budget):
            row = []
            for size in reversed(shape):
                i, level = divmod(i, size)
                row.append(level)
            rows.append(tuple(reversed(row)))
    else:
        raise ModelError("Unknown sampling method.")
    for i, axis in enumerate(axes.values()):
        freq = Counter(row[i] for row in rows)
        axis["counts"] = [freq[j] for j in range(shape[i])]
    plans = []
    for row in rows:
        ids = [a["levels"][i]["id"] for a, i in zip(axes.values(), row, strict=True)]
        ids = [i for i in ids if i is not None]
        # Independent combinations must pass their own compiler. A proposal grants no execution rights.
        route = ("control" if not ids else "single" if len(ids) == 1 else
                 "native_pair" if set(factors) == set(NATIVE) else "review_required")
        plans.append(dict(indices=list(row), ids=ids, route=route))
    return dict(method=method, seed=seed, factors=factors, axes=axes, cartesian_size=count, designs=plans,
                needs_separate_control=not any(p["route"] == "control" for p in plans))


def frozen_design(values):
    from .store import study_path, require_visible_study
    from ..energyplus.catalog import read_json
    from ..workspace import fingerprint
    folder = study_path(values["study_id"])
    require_visible_study(folder)
    from .memory import digest
    contract = read_json(folder/"contract.json")
    state = read_json(folder/"state.json")
    if state.get("contract_digest") and state["contract_digest"] != digest(contract):
        raise ModelError("Frozen contract changed.")
    if contract["case"].get("resilience_index") != "SET" or contract["case"].get("annual"):
        raise ModelError("Requires an outage-only SET contract.")
    report = design(contract.get("candidates", []), values["factors"], values["method"], values["budget"], values["seed"])
    return dict(study_id=values["study_id"], contract_sha256=fingerprint(folder/"contract.json"), **report)
