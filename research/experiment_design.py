"""Decision support using only the supplied trial and frozen parents."""
from collections import defaultdict
from math import isfinite
from statistics import median

from ..energyplus.catalog import ModelError


def finite(n):
    return type(n) in (int, float) and isfinite(n)


def family(option):
    p = option["parameter"]
    # Only compare SHGC trends at fixed U and VT.
    target = option["target"]["object_id"]
    if p.get("name") == "inner_door_policy":
        target += "-" + option["id"]  # Categorical strategies have no numeric direction.
    if shade := p.get("shade"):
        target += "-" + shade["id"]
    if board := p.get("board"):
        target += "-" + board["material_id"]
    if glass := p.get("product"):
        target += f"-u{glass['u_factor']}-vt{glass['visible_transmittance']}"
    return option["type"], target, p["name"], p["unit"]


def summarize_metrics(step):
    rows = step.get("metrics", [])
    regressions = [{"metric": r["id"], "zone": r.get("zone")} for r in rows if r.get("status") == "worsened"]
    annual = step.get("annual", {}).get("metrics", [])
    return dict(regressions=len(regressions), examples=regressions[:3],
                limited=sum(not finite(r.get("delta")) or r.get("status") == "censored" for r in rows),
                annual_regressions=sum(r.get("status") == "worsened" for r in annual) if annual else None)


def observed_deltas(prior, transfer):
    observed = defaultdict(list)
    for fact in (transfer or {}).get("semantic", []):
        observed[fact["id"]].append(fact["median_delta"])
    for step in prior:
        if finite(step.get("score", {}).get("delta")):
            observed[step["option_id"]].append(step["score"]["delta"])
    return observed


def declining_directions(candidates, prior, transfer, available):
    """Defer extrapolation beyond a declining measured edge of the same parameter."""
    observed = observed_deltas(prior, transfer)
    series = defaultdict(list)
    tolerance = 1e-6
    for option in candidates:
        scores = observed.get(option["id"])
        if scores and max(scores) - min(scores) <= tolerance:
            series[family(option)].append((option["parameter"]["value"], median(scores), option["id"]))
    blocked = {}
    for key, points in series.items():
        if len({p[0] for p in points}) < 2:
            continue
        ordered = sorted(points)
        for outer, inner, direction in ((ordered[0], ordered[1], -1), (ordered[-1], ordered[-2], 1)):
            if outer[0] == inner[0] or outer[1] >= inner[1] - tolerance:
                continue
            for option in available:
                value = option["parameter"]["value"]
                if family(option) == key and direction * (value - outer[0]) > 0:
                    blocked[option["id"]] = {"edge": outer[2], "comparison": inner[2], "outward": direction}
    return blocked


def propose(values, *, candidates, prior, transfer, available):
    """Bracket a sign change, probe an unseen family, or extend a successful dose series."""
    observed = observed_deltas(prior, transfer)
    improve = values.get("search_goal") == "improve"
    latest = {row["option_id"]:row for row in prior}
    series = defaultdict(list)
    points = []
    for option in candidates:
        key = option["id"]
        if key not in observed:
            continue
        score = median(observed[key])
        value = option["parameter"]["value"]
        series[family(option)].append((value, score, key))
        point = dict(id=key, delta=round(score, 5), value=value, measure=option["type"])
        if key in latest:
            row = latest[key]
            point.update(round=row["round"], **summarize_metrics(row))
            error = row.get("verification_result", {}).get("prediction_error")
            if finite(error):
                point["prediction_error"] = round(error, 5)
        if max(observed[key])-min(observed[key]) > 1e-6:
            point["conflicting_replays"] = True
            series[family(option)].pop()
        points.append(point)
    ranks = []
    levels = defaultdict(list)
    for item in available:
        levels[family(item)].append(item["parameter"]["value"])
    centers = {key:median(values) for key, values in levels.items()}
    for item in available:
        key = item["id"]
        p = item["parameter"]
        x = p["value"]
        data = sorted(series[family(item)])
        left = [r for r in data if r[0] < x]
        right = [r for r in data if r[0] > x]
        if not improve and left and right and (left[-1][1] > 0) != (right[0][1] > 0):
            a, b = left[-1], right[0]
            rank = (0, abs(x-(a[0]+b[0])/2))
            goal, refs = "narrow_sign_change", [a[2], b[2]]
        elif not data:
            span = max(levels[family(item)]) - min(levels[family(item)])
            rank = (1, abs(x-centers[family(item)])/(span or 1))
            goal, refs = "screen_new_family", []
        else:
            best = max(data, key=lambda a: a[1])
            rank = (2 if best[1] > 0 else 3, -best[1], abs(x-best[0]))
            goal, refs = "test_neighbor" if best[1] > 0 else "challenge_negative_result", [best[2]]
        ranks.append((rank, key, dict(id=key, goal=goal, contrasts=refs)))
    order = [row for _, _, row in sorted(ranks)]
    return dict(observations=points, shortlist=order[:4], untried=len(available),
                question="Does the frozen intervention raise the outage score above baseline?",
                caution="One simulation condition. Replays are not independent trials. Check zone and annual regressions.")


def verify(values, *, step):
    """The fixed primary test is independent of any free-text interpretation."""
    score = step["score"]
    delta = score["candidate"] - score["baseline"]
    if not finite(delta) or abs(score["delta"] - delta) > 1e-8 or not finite(score["delta"]):
        raise ModelError("Inconsistent score comparison")
    prediction = validate_test(values["test"], step["option_id"])
    return dict(delta=delta, direction_match=((prediction > 0) - (prediction < 0) ==
                (delta > 0) - (delta < 0)) if prediction is not None else None, outcome="improved" if delta > 0 else "worsened" if delta < 0 else "unchanged",
                prediction_error=delta-prediction if finite(prediction) else None,
                **summarize_metrics(step))


def compact_history(history):
    """Keep the most recent observation in detail and older decisions as a bounded ledger."""
    if not history:
        return []
    recent = history[-1]
    older = [{k: row[k] for k in ("round", "option_id", "delta") if k in row} for row in history[-9:-1]]
    return [*older, recent]


def registration(step, contract_digest):
    validate_test(step["test"], step["option_id"])
    return dict(contract=contract_digest, round=step["round"], test=step["test"],
                hypothesis=step["hypothesis"], based_on=step["based_on"])


def validate_test(spec, option_id):
    if spec["option_id"] != option_id or spec["endpoint"] != "outage_score_delta" or spec["threshold"] != 0:
        raise ModelError("Unexpected test specification")
    prediction = spec.get("expected_delta")
    if prediction is not None and (not finite(prediction) or not -100 <= prediction <= 100):
        raise ModelError("Invalid forecast")
    return prediction
