"""Reproducible offline test on the three archived ty1218 3x3 grids. No LLM or solver."""
import argparse
import json
from itertools import permutations
from pathlib import Path
from random import Random
from statistics import fmean

import numpy as np

from ..energyplus.catalog import ModelError, read_json
from ..workspace import workspace_path, fingerprint

POLICIES = ("random", "fixed_max", "lhs_random", "lhs_gp_ucb", "lhs_gp_permuted")


def gp_choice(space, seen, rng):
    """Fixed RBF GP with a UCB acquisition. Access only coordinates and observed labels."""
    pending = [k for k in sorted(space) if k not in seen]
    if not pending or not seen:
        raise ModelError("Need both observed and unobserved designs.")
    x = np.asarray([space[k] for k in seen])
    y = np.asarray(list(seen.values()))
    z = np.asarray([space[k] for k in pending])
    if not all(np.isfinite(a).all() for a in (x,y,z)):
        raise ModelError("Non-finite GP inputs.")

    def kernel(a, b):
        return np.exp(-np.square(a[:,None,:]-b[None,:,:]).sum(axis=2)/(2*.6**2))

    covariance = kernel(x,x) + np.eye(len(x))*1e-6
    cross = kernel(x,z)
    weights = np.linalg.solve(covariance, cross)
    mean = weights.T @ ((y-y.mean()) / max(float(y.std()), 1e-8))
    sigma = np.sqrt(np.maximum(0,1-(weights*cross).sum(axis=0)))
    acquisition = mean + 1.5*sigma
    return pending[rng.choice(np.flatnonzero(np.isclose(acquisition, acquisition.max())).tolist())]


def play(space, reveal, policy, seed, budget=5):
    rng = Random(seed)
    keys = sorted(space)
    if policy not in POLICIES or not 3 <= budget <= len(keys):
        raise ModelError("Invalid policy or budget.")
    rng.shuffle(keys)
    if policy == "fixed_max":
        keys.sort(key=lambda k: sum(space[k]), reverse=True)
    elif policy.startswith("lhs"):
        by_xy = {xy:k for k, xy in space.items()}
        xs, ys = [sorted(set(col)) for col in zip(*space.values())]
        # Exactly one point per level per axis. Control already available outside budget.
        latin = [list(zip(xs,order)) for order in permutations(ys) if all(p in by_xy for p in zip(xs,order))]
        first = [by_xy[p] for p in rng.choice(latin)]
        rng.shuffle(first)
        keys = first + [k for k in keys if k not in first]
    seen, curve = {}, []
    for i in range(budget):
        if i >= 3 and policy.startswith("lhs_gp"):
            observed = seen
            if policy == "lhs_gp_permuted":
                labels = list(seen.values())
                Random(f"{seed}/{i}").shuffle(labels)
                observed = dict(zip(seen,labels))
            key = gp_choice(space, observed, rng)
        else:
            key = keys[i]
        if key in seen:
            raise ModelError("Repeated trial.")
        seen[key] = reveal(key)
        curve.append(max(0.,max(seen.values())))
    return curve


def benchmark(root, seeds=100):
    evidence = read_json(root/"SET-replay.json")
    manifest = read_json(root/"manifest.json")
    space = {k:(v.get("shgc_reduction",0.),v.get("thickness_increase",0.)) for k,v in manifest["space"].items()}
    if len(space) != 8 or sorted(map(lambda col:len(set(col)), zip(*space.values()))) != [3,3]:
        raise ModelError("Expected archived two-factor grids.")
    panels = []
    for event, meta in zip(evidence["events"],evidence["panels"],strict=True):
        path = workspace_path(meta["path"])
        if fingerprint(path) != meta["sha256"]:
            raise ModelError("Archive fingerprint mismatch.")
        report = read_json(path)
        scores = {"+".join(r["options"]):r["scores"]["SET"] for r in report["rows"]}
        base = scores.pop("")
        if scores.keys() != space.keys() or len(report["rows"]) != 9 or report["minutes"] != 10:
            raise ModelError("Expected matched screening panel.")
        table = {k:v-base for k,v in scores.items()}
        policies = {}
        for policy in POLICIES:
            runs = [play(space, table.__getitem__, policy, seed) for seed in range(seeds)]
            policies[policy] = dict(mean_best_curve=list(map(fmean,zip(*runs))), mean_best=fmean(map(fmean,runs)),
                                    hit_rate=fmean(float(r[-1]==max(table.values())) for r in runs))
        panels.append(dict(event=event, sha256=meta["sha256"], best=max(table.values()), policies=policies))
    return dict(scope="SET screening replay only, B517–519, 5 reveals per seed plus control", seeds=seeds,
                manifest_sha256=fingerprint(root/"manifest.json"), panels=panels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(benchmark(parser.parse_args().archive), indent=2))
