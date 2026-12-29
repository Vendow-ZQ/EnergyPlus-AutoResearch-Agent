"""Run the same frozen R6 designs on one and two workers, with fresh physics each time."""
import argparse
from datetime import datetime, timedelta
from time import monotonic

from agent.energyplus.catalog import ModelError, read_json
from agent.metrics.energyplus_sql import open_outputs
from agent.metrics.resilience import thermal_series
from agent.research.autoresearch import DesignBatch, FixedPlanner, ResearchIntent, run_research
from agent.research.autoresearch.native import native_orchestrator
from agent.research.outage_study import create_batch, drive_batch
from agent.research.store import save_json, study_path
from agent.workspace import display_path, fingerprint, workspace_path


ZONES = ["TZ_F05_B517", "TZ_F05_B518", "TZ_F05_B519"]
CASE = dict(model_id="taoyuan_11a_b_l0", revision="taoyuan_20261227_r6",
            weather_id="taoyuan_11a_b_l0/taoyuan_20261227_r6/inputs/taoyuan_actual_20260721_20260906_1min.epw",
            zones=ZONES, outage_date="2026-08-09", start_hour="00", outage_hours=24,
            resilience_index="SET", max_rounds=4, policy="reference")
GLASS, ROOF = "window_glazing-015187ca5f442a", "roof-v1-mw-100"
DESIGN = DesignBatch(method="factorial", rows=((), (GLASS,), (ROOF,), (GLASS, ROOF)))
INTENT = ResearchIntent(hypothesis="同一设计在不同并发度下复现相同的 SET。",
                        evidence_required="独立求解，逐项核对实投输入、断电审计和时序。",
                        limitations="桃源 R6 单次断电，整栋改造，三间卧室评价。",
                        next_step="若有偏差，按输入、求解、计分顺序定位。",
                        factors=("window_glazing", "roof_insulation"), max_runs=len(DESIGN.rows))


def peak_workers(rows):
    events = sorted((r[key], delta) for r in rows
                    for key, delta in (("solver_start_ns", 1), ("solver_end_ns", -1)))
    active = peak = 0
    for _, change in events:
        active += change
        peak = max(active, peak)
    return peak


def run_arm(study_id, minutes, workers):
    arm = native_orchestrator(study_id, [GLASS, ROOF], design=lambda intent, state: DESIGN,
                              budget=len(DESIGN.rows), minutes=minutes, workers=workers)
    print(f"workers={workers}  {display_path(arm.folder)}", flush=True)
    start = monotonic()
    result = run_research("L1 串并行一致性", FixedPlanner((INTENT,)), arm, max_rounds=1)
    elapsed = monotonic() - start
    evidence, = result.context.history
    if (evidence.rejection or evidence.unverified or evidence.spent != len(DESIGN.rows) or evidence.remaining
            or tuple(obs.options for obs in evidence.observations) != DESIGN.rows):
        raise ModelError(f"Incomplete arm: see {arm.folder}/round-1 ({evidence.unverified}, {evidence.rejection})")
    rows = []
    for obs in evidence.observations:
        row = read_json(arm.folder.parent / "artifacts" / f"{obs.run_id}.json")
        path = workspace_path(row["folder"])
        if (row["cache_hit"] or not path.is_relative_to(arm.folder.parent / "artifacts")
                or row["scores"]["SET"] != obs.set_score or tuple(row["options"]) != obs.options
                or row["inputs"]["in.idf"] != row["outputs"]["in.idf"]
                or any(fingerprint(path / name) != digest for name, digest in row["outputs"].items())):
            raise ModelError(f"Invalid fresh artifact for {obs.run_id}")
        rows.append(row)
    peak = peak_workers(rows)
    if peak != workers or len({row["inputs"]["in.idf"] for row in rows}) != len(DESIGN.rows):
        raise ModelError("Unexpected concurrency or duplicate physical inputs.")
    print(f"verified {len(rows)} runs in {elapsed:.2f}s", flush=True)
    # A laptop may sleep during a solve. Preserve its physics but flag timing discrepancies.
    drift = [round((r["solver_end_ns"] - r["solver_start_ns"]) / 1e9 - r["solver_s"], 3) for r in rows]
    return dict(ledger=display_path(arm.folder), workers=workers, peak_workers=peak,
                wall_s=elapsed, clock_minus_monotonic_s=drift), rows


def compare_pair(left, right):
    for key in ("inputs", "options", "coverage", "audit", "metrics", "scores", "air_peak_c", "diagnostics"):
        if left[key] != right[key]:
            raise ModelError(f"{left['options']}: different {key}")
    start = datetime.fromisoformat(CASE["outage_date"])
    window = (start, start + timedelta(hours=CASE["outage_hours"]))
    paths = [workspace_path(row["folder"]) / "eplusout.sql" for row in (left, right)]
    if paths[0].samefile(paths[1]):
        raise ModelError("Serial and parallel tasks must not share a SQL file.")
    warmup = []
    for path in paths:
        lines = path.with_name("eplusout.eio").read_text(errors="replace").splitlines()
        days, = [int(line.split(",")[1]) for line in lines if line.startswith("Environment:WarmupDays,")]
        warmup.append(days)
    if warmup[0] != warmup[1]:
        raise ModelError("Warmup duration differs.")
    with open_outputs(paths[0]) as a, open_outputs(paths[1]) as b:
        # Exclude job timestamps and runtimes. Compare all physical values with their keys and time axis.
        for table in ("ReportDataDictionary", "Time", "ReportData"):
            query = f"SELECT * FROM {table} ORDER BY 1"
            count = 0
            for count, (x, y) in enumerate(zip(a.execute(query), b.execute(query), strict=True), 1):
                if x != y:
                    raise ModelError(f"{left['options']}: different {table} row {count}")
            if not count:
                raise ModelError(f"Missing {table}")
        samples = 0
        max_delta = 0.0
        for x, y in zip(thermal_series(a, ZONES, window), thermal_series(b, ZONES, window), strict=True):
            if x[0] != y[0] or not (x[1] == y[1]).all():
                raise ModelError("SET sample keys differ.")
            samples += len(x[1])
            max_delta = max(max_delta, float(abs(x[2]["SET"] - y[2]["SET"]).max()))
        if max_delta or samples != len(ZONES) * left["metrics"]["scored_event_intervals"]:
            raise ModelError("Incomplete or different SET traces.")
    return dict(options=left["options"], coverage=left["coverage"], idf=left["inputs"]["in.idf"],
                set_score=left["scores"]["SET"], max_abs_set_delta_c=max_delta, event_set_samples=samples,
                warmup_days=warmup[0], equal_report_rows=count, equal_diagnostics=len(left["diagnostics"]),
                degree_hours_c_h={z: left["metrics"]["zones"][z]["SET"]["degree_hours_c_h"] for z in ZONES},
                solver_s=[left["solver_s"], right["solver_s"]])


def verify(study_id, minutes):
    source = study_path(study_id)
    contract = read_json(source / "contract.json")
    if any(contract["case"][key] != value for key, value in CASE.items()):
        raise ModelError("Expected the R6 three-zone reference case.")
    serial, a = run_arm(study_id, minutes, 1)
    parallel, b = run_arm(study_id, minutes, 2)
    scopes = [read_json(workspace_path(arm["ledger"]) / "protocol.json")["scope"] for arm in (serial, parallel)]
    if scopes[0] != scopes[1] or scopes[0]["contract_sha256"] != fingerprint(source / "contract.json"):
        raise ModelError("Study context changed between arms.")
    baseline = read_json(source / "state.json")["baseline"]
    reference = dict(result=baseline["run_result"]["result"], audit=baseline["run_result"]["audit"],
                     weather=contract["case"]["weather_id"], set_score=baseline["score"]["score"],
                     degree_hours_c_h={z: baseline["metrics"][z]["SET"]["degree_hours_c_h"] for z in ZONES})
    pairs = [compare_pair(x, y) for x, y in zip(a, b, strict=True)]
    timing_ok = all(abs(d) <= 1 for arm in (serial, parallel) for d in arm["clock_minus_monotonic_s"])
    speedup = serial["wall_s"] / parallel["wall_s"] if timing_ok else None
    report = dict(study_id=study_id, case=CASE, minutes=minutes, scope=scopes[0], reference=reference,
                  serial=serial, parallel=parallel, speedup=speedup,
                  solver=a[0]["inputs"]["solver"], epw=a[0]["inputs"]["epw"], audit=a[0]["audit"], pairs=pairs)
    path = workspace_path(parallel["ledger"]).parent / "serial-parallel.json"
    save_json(path, report)
    timing = f"{speedup:.2f}x" if timing_ok else "Clock discontinuity, timing excluded"
    print(f"Exact match. {timing}. {display_path(path)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--study", help="Prepared R6 study ID")
    source.add_argument("--prepare", action="store_true", help="Create a new one-minute baseline first")
    parser.add_argument("--minutes", type=int, choices=(1, 10), default=10)
    args = parser.parse_args()
    if args.prepare:
        args.study = create_batch(dict(CASE, description="L1 R6 serial parallel validation"))
        print(f"Preparing {args.study}", flush=True)
        drive_batch(args.study, prepare_only=True)
    verify(args.study, args.minutes)
