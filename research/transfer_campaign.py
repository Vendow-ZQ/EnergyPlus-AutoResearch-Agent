"""Paired finite-budget experiments over audited, shared EnergyPlus response panels."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from statistics import mean
from time import monotonic, sleep

from ..energyplus.catalog import ModelError, read_json, valid_id
from ..workspace import candidate_lock, display_path, fingerprint, workspace_path
from . import transfer_policy
from .compare_fidelity import verify_report
from .physics_matrix import GLASS, ROOF, check_stop, confirm_variant, matrix, native_context
from .store import require_visible_study, save_json, study_path

DESIGN = [[0, []], [1, []], [1, [1]], [2, []], [2, [1, 3]]]


def now():
    return datetime.now(UTC).isoformat()


def freeze(path, value):
    if path.exists():
        if read_json(path) != value:
            raise ModelError(f"Frozen research record changed: {path.name}")
    else:
        save_json(path, value)


def make_space(options):
    if any("board" in o["parameter"] for o in options):
        raise ModelError("Historical thickness-only transfer cannot represent board replacement.")
    if any("product" in o["parameter"] for o in options):
        raise ModelError("This legacy transfer protocol requires fixed U and VT, not product substitutions.")
    space = {}
    axes = []
    for kind, name, direction, unit in [(GLASS, "shgc_reduction", -1, "1"), (ROOF, "thickness_increase", 1, "m")]:
        members = [item for item in options if item["type"] == kind]
        if len(members) != 2 or any(item["parameter"]["unit"] != unit for item in members):
            raise ModelError("Expected two SHGC and two insulation choices.")
        changes = {o["id"]: direction*(o["parameter"]["value"]-o["parameter"]["baseline"]) for o in members}
        if len(set(changes.values())) != 2 or min(changes.values()) <= 0:
            raise ModelError("Expected distinct SHGC reductions and insulation increases.")
        axes.append([("", {})]+[(key, {name: value/max(changes.values())}) for key, value in changes.items()])
    for (g, x), (r, y) in product(*axes):
        if g or r:
            space["+".join(filter(None, (g, r)))] = x | y
    return space


def prepare(root, protocol):
    manifest_path = root/"manifest.json"
    if manifest_path.is_file() and read_json(manifest_path).get("objective") != "SET":
        raise ModelError("The historical HI campaign is an archive. Use a new campaign with SET anchors.")
    ids, anchors = protocol["ids"], protocol["anchors"]
    if (protocol["design"] != DESIGN or len(anchors) != 3 or len(set(anchors)) != 3
            or len(ids) != 4 or len(set(ids)) != 4 or type(protocol["budget"]) is not int
            or not 1 <= protocol["budget"] <= 8 or type(protocol["seed"]) is not int):
        raise ModelError("Invalid five-batch protocol.")
    sources, events = {}, []
    context = None
    for sid in anchors:
        folder = study_path(sid)
        require_visible_study(folder)
        contract = read_json(folder/"contract.json")
        case = contract["case"]
        event = (case["outage_date"], case["start_hour"])
        selected = [item for item in contract["candidates"] if item["id"] in ids]
        shared = [contract[k] for k in ("baseline_sha256", "score_method", "measure_scope", "measure_schema",
                                        "weather", "diagnostic_outputs")] + [selected, case["zones"], case["outage_hours"]]
        if (context is not None and shared != context or case.get("annual") or len(selected) != 4
                or case["resilience_index"] != "SET" or events and event[0] <= events[-1][0]):
            raise ModelError("Requires matched SET baselines, scoring and candidates across increasing outage dates.")
        context = shared
        events.append(event)
        sources[sid] = fingerprint(folder/"contract.json")
    space = make_space(selected)
    manifest = dict(objective="SET", protocol_sha256=fingerprint(root/"protocol.json"),
                    policy_sha256=fingerprint(Path(transfer_policy.__file__)),
                    sources=sources, events=[list(e) for e in events], space=space,
                    parameters={o["id"]: o["parameter"] for o in selected})
    freeze(manifest_path, manifest)
    return space


def panel(root, sid, ids, workers):
    """Only reuse reports sealed locally at creation. Recheck raw inputs/outputs on every replay."""
    deadline = monotonic()+900
    while read_json(study_path(sid)/"state.json").get("baseline_status") == "preparing":
        check_stop(root/"stop")
        if monotonic() > deadline:
            raise ModelError("Baseline still preparing. Resume after checking the Web job.")
        sleep(3)
    receipt = root/f"{sid}.json"
    if not receipt.exists():
        started = now()
        path = matrix(sid, ids, workers=workers, reuse=True, cancel_file=root/"stop")
        save_json(receipt, dict(path=display_path(path), sha256=fingerprint(path), start=started, end=now()))
    link = read_json(receipt)
    path = workspace_path(link["path"])
    if path.parent.parent != workspace_path(f"workbench/physics/{sid}") or fingerprint(path) != link["sha256"]:
        raise ModelError("Panel receipt mismatch.")
    report = verify_report(path)
    _, _, run, sql, idf, _, _, _ = native_context(sid, ids)
    screen_weather = fingerprint(path.parent/"screen.epw")
    if (report["study_id"] != sid or report["ids"] != ids or report["minutes"] != 10 or report.get("trim")
            or report["baseline_sql"] != fingerprint(sql) or report["baseline_idf"] != fingerprint(idf)
            or report["source_weather_sha256"] != run.settings["weather_sha256"]
            or any(r["inputs"]["solver"] != run.settings["solver_sha256"] or
                   r["inputs"]["epw"] != screen_weather for r in report["rows"])):
        raise ModelError("Inconsistent physical evidence.")
    rows = {"+".join(r["options"]): r for r in report["rows"]}
    if len(rows) != 9 or len(report["rows"]) != 9:
        raise ModelError("Missing or repeated factorial cell.")
    return rows, dict(**link, study=sid, elapsed_s=report["elapsed_s"],
                      reused=sum(r["cache_hit"] for r in rows.values()),
                      solver_s=sum(r["solver_s"] or 0 for r in rows.values()))


def trial(space, prior, reveal, budget, seed, *, first=None, journal=None):
    history = []
    incumbent = dict(key="", delta={"SET": 0.})
    for step in range(1, budget+1):
        action = transfer_policy.decide(space, prior, history, seed)
        if first and step == 1:
            action["key"] = first
        key = action["key"]
        if key not in space or key in {r["key"] for r in history}:
            raise ModelError("Invalid or duplicate choice.")
        if journal:
            freeze(journal/f"{step}-decision.json", action)
        observation = reveal(key)
        if observation["delta"]["SET"] > incumbent["delta"]["SET"]:
            incumbent = dict(key=key, delta=observation["delta"])
        history.append(dict(**action, **observation, incumbent=incumbent))
        if journal:
            freeze(journal/f"{step}-observation.json", history[-1])
    return dict(rounds=history, best=incumbent, auc=mean(r["incumbent"]["delta"]["SET"] for r in history))


def oracle(rows):
    base = rows[""]["scores"]["SET"]

    def reveal(key):
        row = rows[key]
        score = row["scores"]["SET"]
        return dict(scores={"SET": score}, delta={"SET": score-base},
                    source=row["folder"], sql_sha256=row["outputs"]["eplusout.sql"])
    return reveal


def summarize(panels, batches, space, spec):
    comparisons = []
    for event, control, learned in [(1, 2, 3), (2, 4, 5)]:
        rows = panels[event]
        cold, warm = batches[control], batches[learned]
        optimum = max(r["scores"]["SET"] for r in rows.values()) - rows[""]["scores"]["SET"]
        def hit(batch):
            return next((n for n, r in enumerate(batch["rounds"], 1)
                         if r["incumbent"]["delta"]["SET"] == optimum), None)
        def replay(prior, first=None):
            return trial(space, prior, oracle(rows), spec["budget"], spec["seed"], first=first)["auc"]
        cold_starts = [replay([], first=k) for k in space]
        fixed = max(space, key=lambda k: sum(space[k].values()))
        comparisons.append(dict(control=control, learned=learned, primary_gain=warm["auc"]-cold["auc"],
                                final_gain={"SET": warm["best"]["delta"]["SET"]-cold["best"]["delta"]["SET"]},
                                panel_best=optimum, hit=[hit(cold), hit(warm)], cold_start_mean=mean(cold_starts),
                                cold_start_range=[min(cold_starts), max(cold_starts)],
                                fixed_max_delta=oracle(rows)(fixed)["delta"],
                                v1_auc=replay([batches[1]["rounds"]])))
    return comparisons


def learning_review(summary):
    """Exploratory regression gate. Never update a live search policy on a small pilot."""
    paired = summary["comparisons"]
    last = summary["batches"][-1]
    marginal = last["auc"] - paired[-1]["v1_auc"]
    gaps = [summary["batches"][p["learned"]-1]["auc"] - max(0., p["fixed_max_delta"]["SET"]) for p in paired]
    reasons = []
    if any(p["primary_gain"] <= 0 for p in paired):
        reasons.append("transfer_not_consistently_better")
    if any(min(p["final_gain"].values()) < 0 for p in paired):
        reasons.append("final_score_regression")
    if marginal <= 0:
        reasons.append("no_increment_over_first_update")
    if min(gaps) <= 0:
        reasons.append("not_better_than_fixed_max")
    return dict(mean_primary_gain=mean(p["primary_gain"] for p in paired), v2_minus_v1=marginal,
                versus_fixed_max=gaps, reasons=reasons, decision="hold" if reasons else "independent_validation_required")


def execute(root, workers=4):
    spec = read_json(root/"protocol.json")
    space = prepare(root, spec)
    panels, costs, batches = {}, [], {}
    for number, (event, parents) in enumerate(DESIGN, 1):
        check_stop(root/"stop")
        sid = spec["anchors"][event]
        if event not in panels:
            panels[event], cost = panel(root, sid, spec["ids"], workers)
            costs.append(cost)
        rows = panels[event]
        if set(rows) != set(space) | {""}:
            raise ModelError("Panel does not match frozen choices.")
        folder = root/f"B{number:02}"
        folder.mkdir(exist_ok=True)
        prior = [batches[i]["rounds"] for i in parents]
        start = monotonic()
        freeze(folder/"contract.json", dict(manifest=fingerprint(root/"manifest.json"), panel=costs[event]["sha256"],
               parents={str(i): fingerprint(root/f"B{i:02}/result.json") for i in parents}))
        outcome = trial(space, prior, oracle(rows), spec["budget"], spec["seed"], journal=folder)
        result = dict(batch=number, study=sid, parents=parents, baseline={"SET": rows[""]["scores"]["SET"]}, **outcome)
        freeze(folder/"result.json", result)
        if not (folder/"timing.json").exists():
            save_json(folder/"timing.json", dict(end=now(), decision_and_io_s=monotonic()-start, model_requests=0, tokens=0))
        batches[number] = result
        print(folder, flush=True)
    summary = dict(batches=list(batches.values()), panels=costs, comparisons=summarize(panels, batches, space, spec))
    freeze(root/"results.json", summary)
    freeze(root/"review.json", learning_review(summary))
    return summary


def confirm(root, summary):
    def validate(batch):
        folder = root/f"B{batch['batch']:02}"
        path = folder/"full.json"
        key = batch["best"]["key"]
        ids = key.split("+") if key else []
        with candidate_lock(folder):
            result = confirm_variant(batch["study"], ids, root/"stop")
            result["screen_minus_full_delta"] = {k: batch["best"]["delta"][k]-v for k, v in result["delta"].items()}
            if path.exists():
                original = read_json(path)
                for record in (result, original):
                    record.pop("elapsed_s")
                    for name in ("elapsed_s", "solver_s", "cache_hit"):
                        record.get("candidate", {}).pop(name, None)
                if original != result:
                    raise ModelError("Full resolution verification changed.")
            else:
                save_json(path, result)
        return path

    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(validate, [summary["batches"][i] for i in (2, 4)]))
    freeze(root/"confirmed.json", {display_path(p): fingerprint(p) for p in paths})


def campaign_dir(name):
    if not valid_id(name):
        raise ModelError("Invalid campaign ID.")
    return workspace_path(f"workbench/campaigns/{name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign")
    parser.add_argument("--init", type=Path, help="Initialize a new campaign using a protocol JSON")
    parser.add_argument("--workers", type=int, default=4, choices=range(1,9))
    parser.add_argument("--confirm", action="store_true", help="Run both holdout nominations at the baseline timestep")
    args = parser.parse_args()
    root = campaign_dir(args.campaign)
    if args.init:
        root.mkdir(parents=True, exist_ok=False)
        save_json(root/"protocol.json", read_json(args.init))
    with candidate_lock(root, blocking=False):
        summary = execute(root, args.workers)
        if args.confirm:
            confirm(root, summary)
