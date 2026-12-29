"""Aggregate local research telemetry. Only an explicit CLI action imports current-turn counts."""
import json
import os
from datetime import datetime
from pathlib import Path
from uuid import UUID

from ..energyplus.catalog import ModelError, read_json, valid_id
from ..workspace import workspace_path
from .token_estimate import historical_estimate
from .store import save_json, study_path


def turn_counts(lines):
    """Difference cumulative counters across the latest task, ignoring duplicated terminal snapshots."""
    start = before = end = last = None
    keys = ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")
    for line in lines:
        if not line.endswith("\n") or ('"token_count"' not in line and '"task_started"' not in line):
            continue
        event = json.loads(line)
        if event.get("type") != "event_msg":
            continue
        data = event["payload"]
        if data.get("type") == "task_started":
            start, before, end = event["timestamp"], last, None
        elif data.get("type") == "token_count" and data.get("info"):
            info = data["info"]
            current = info.get("total_token_usage")
            if not current or not all(type(current.get(k)) is int for k in keys):
                continue
            if start and before is None:
                delta = info.get("last_token_usage") or {}
                if not all(type(delta.get(k)) is int for k in keys):
                    raise ModelError("No initial usage counter.")
                before = {k: current[k]-delta[k] for k in keys}
            last, end = current, event["timestamp"]
    if not start or not end or not before:
        raise ModelError("No task-level token counters available.")
    values = {k: last[k]-before[k] for k in keys}
    if (min(values.values()) < 0 or values["input_tokens"]+values["output_tokens"] != values["total_tokens"]
            or values["cached_input_tokens"] > values["input_tokens"]):
        raise ModelError("Inconsistent token counters.")
    return dict(start=start, end=end, elapsed_s=(datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds(),
                **values)


def capture_turn():
    """Never expose the session files or an arbitrary path via the Web server."""
    thread = str(UUID(os.environ["CODEX_THREAD_ID"]))
    sessions = Path(os.environ.get("CODEX_HOME", Path.home()/".codex"))/"sessions"
    path = max(sessions.glob(f"**/rollout-*-{thread}*.jsonl"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if not path or path.is_symlink():
        raise ModelError("Current thread telemetry unavailable.")
    with path.open() as source:
        usage = turn_counts(source)
    folder = workspace_path("workbench/development")
    folder.mkdir(parents=True, exist_ok=True)
    save_json(folder/(datetime.fromisoformat(usage["start"]).strftime("%Y%m%dT%H%M%S%f")+".json"), usage)
    return usage


def aggregate_requests(summary):
    calls = summary["model_requests"]
    def total(field):
        counts = [(request.get("usage") or {}).get(field) for request in calls]
        valid = [n for n in counts if type(n) is int and n >= 0]
        return sum(valid) if valid or not calls else None
    complete = [r["usage"] for r in calls if all(type(n) is int and n >= 0 for n in
                ((r.get("usage") or {}).get(k) for k in ("input", "output")))]
    covered = len(complete)
    estimates = [r["estimate"] for r in calls if r.get("estimate") and not all(
        type((r.get("usage") or {}).get(k)) is int for k in ("input", "output"))]
    combined = complete + estimates
    projected = {k: sum(u[k] for u in combined) for k in ("input", "output")}
    projected["total"] = projected["input"] + projected["output"]
    return dict(requests=len(calls), coverage=covered, estimated_calls=len(estimates),
                estimated_totals=projected if estimates else None,
                estimate_methods=sorted({u["method"] for u in estimates}),
                total=sum(u["input"] + u["output"] for u in complete) if complete else None,
                retries=summary["model_retries"],
                model_s=sum(r.get("duration_ms", 0) for r in calls)/1000,
                simulation_s=sum(summary["simulation_observed_ms"].values())/1000,
                **{key: total(key) for key in ("input", "output", "cached_input")})


def batch_usage(path, state):
    """Partition recorded active intervals, preserving pauses and logical request IDs."""
    groups, requests, jobs = {}, {}, {}
    previous = active = None
    output = {}
    # Older studies lacked request snapshots. Keep reconstructed counts separate
    # from original events, and prefer recorded counters whenever available.
    recovered = {}
    sidecar = path.with_name("usage_estimates.json")
    if sidecar.is_file() and not sidecar.is_symlink():
        try:
            saved = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("study") == state["study_id"] and isinstance(saved.get("calls"), dict):
                recovered = saved["calls"]
        except (OSError, ValueError):
            pass

    def group(key):
        return groups.setdefault(key, dict(model_requests=[], model_retries=0,
                                           simulation_observed_ms={}, elapsed_us=0))

    if path.exists():
        with path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                event = json.loads(line)
                now = datetime.fromisoformat(event["time"])
                stage, number = event.get("stage"), event.get("round")
                kind, status = event["kind"], event.get("status")
                if kind == "status" and status in {"running", "preparing"}:
                    previous = now
                    active = 0 if status == "preparing" else None
                    jobs.clear()
                    continue
                if previous is None:
                    continue
                if kind != "status":
                    if stage in {"baseline", "annual_baseline"}:
                        active = 0
                    elif stage == "planning_next":
                        active = -1
                    elif type(number) is int and number > 0:
                        active = number
                key = active if active is not None else 0
                row = group(key)
                row["elapsed_us"] += max(0, round((now - previous).total_seconds() * 1e6))
                previous = now
                if kind == "status" and status in {"ready", "completed", "paused", "failed", "cancelled"}:
                    previous = None
                elif kind == "model_retry":
                    row["model_retries"] += 1
                elif kind in {"reasoning", "answer_delta"} and event.get("request_id"):
                    output.setdefault(event["request_id"], []).append(event["text"])
                elif kind == "thinking" and event.get("request_id"):
                    rid = event["request_id"]
                    if rid not in requests:
                        requests[rid] = {"start": now}
                        row["model_requests"].append(requests[rid])
                    call = requests[rid]
                    call["duration_ms"] = event.get("duration_ms", round((now-call["start"]).total_seconds()*1000))
                    if event.get("usage"):
                        call["usage"] = event["usage"]
                    if event.get("estimate"):
                        call["estimate"] = event["estimate"]
                    elif status == "completed" and rid in output and not all(
                            type((call.get("usage") or {}).get(k)) is int for k in ("input", "output")):
                        folder = path.parent / "requests"
                        source = folder / f"{rid}.json"
                        if valid_id(rid) and not folder.is_symlink() and not source.is_symlink():
                            try:
                                call["estimate"] = historical_estimate(source, source.stat().st_mtime_ns,
                                                                       "".join(output[rid]))
                            except (OSError, ValueError, KeyError, TypeError):
                                pass  # Historical requests may predate evidence capture.
                        fallback = recovered.get(rid)
                        if ("estimate" not in call and isinstance(fallback, dict)
                                and isinstance(fallback.get("method"), str)
                                and all(type(fallback.get(k)) is int and fallback[k] >= 0 for k in ("input", "output"))):
                            call["estimate"] = fallback
                    if status != "running":
                        output.pop(rid, None)
                elif kind == "simulation":
                    job = (key, stage)
                    if status in {"queued", "preparing", "running"}:
                        jobs.setdefault(job, now)
                    elif job in jobs and status:
                        ms = round((now-jobs.pop(job)).total_seconds()*1000)
                        times = row["simulation_observed_ms"]
                        times[stage] = times.get(stage, 0) + ms

    for receipt in path.parent.glob("reflection-usage/*.json"):
        if receipt.resolve() != receipt:
            continue
        call = read_json(receipt)
        row = group(-2)
        row["model_requests"].append(call)
        row["model_retries"] += call["retries"]
        row["elapsed_us"] += call["duration_ms"] * 1000

    def summarize(rows):
        result = aggregate_requests(dict(
            model_requests=[call for row in rows for call in row["model_requests"]],
            simulation_observed_ms={i: sum(row["simulation_observed_ms"].values()) for i,row in enumerate(rows)},
            model_retries=sum(row["model_retries"] for row in rows)))
        result["elapsed_s"] = sum(row["elapsed_us"] for row in rows)/1e6 if rows else None
        return result

    rounds = []
    numbers = set(groups) | {r["round"] for r in state["rounds"]}
    for n in sorted(numbers, key=lambda i: (i < 0, abs(i))):
        rounds.append(dict(round=n, **summarize([groups[n]] if n in groups else [])))
    return dict(study=state["study_id"], title=state.get("title"), description=state.get("description", ""), created_at=state.get("created_at", ""),
                status=state["status"], rounds=rounds, **summarize(list(groups.values())))


def batch_snapshot():
    studies, errors = [], []
    for path in study_path("inventory").parent.glob("*/state.json"):
        sid = path.parent.name
        events = path.with_name("events.jsonl")
        if not valid_id(sid) or (path.parent/".deleted").exists():
            continue
        try:
            if study_path(sid) != path.parent or path.is_symlink() or events.is_symlink():
                continue
            studies.append(batch_usage(events, read_json(path)))
        except (OSError, ValueError, TypeError, KeyError, ModelError):
            errors.append(sid)
    studies.sort(key=lambda r: (r["created_at"], r["study"]), reverse=True)
    return dict(studies=studies, errors=errors)


def snapshot():
    data = batch_snapshot()
    studies, errors, campaigns = data["studies"], data["errors"], []
    for path in sorted(workspace_path("workbench/campaigns").glob("*/manifest.json"), reverse=True):
        folder = path.parent
        if not valid_id(folder.name) or path.resolve() != path:
            continue
        try:
            if any(p.is_symlink() for p in [*folder.glob("B[0-9][0-9]"), *folder.glob("B[0-9][0-9]/*.json"),
                                               folder/"results.json", folder/"review.json"]):
                raise ModelError("Linked campaign records are not supported.")
            manifest = read_json(path)
            uses_set = manifest.get("objective") == "SET"
            batches, full, panels = [], [], []
            for result in sorted(folder.glob("B[0-9][0-9]/result.json")):
                item = read_json(result)
                timing = read_json(result.with_name("timing.json"))
                batches.append(dict(batch=item["batch"], parents=item["parents"],
                                    rounds=len(item["rounds"]),
                                    trajectory=[r["incumbent"]["delta"]["SET"] for r in item["rounds"]] if uses_set else [],
                                    auc=item["auc"] if uses_set else None,
                                    best=item["best"]["delta"]["SET"] if uses_set else None,
                                    study=item["study"], **timing))
                if result.with_name("full.json").exists():
                    validated = read_json(result.with_name("full.json"))
                    full.append(dict(batch=item["batch"], delta=validated["delta"]["SET"], elapsed_s=validated["elapsed_s"],
                                     reused=validated.get("candidate", {}).get("cache_hit")))
            if (folder/"results.json").exists():
                panels = read_json(folder/"results.json")["panels"]
            review = read_json(folder/"review.json") if uses_set and (folder/"review.json").exists() else None
            campaigns.append(dict(name=folder.name, events=manifest["events"], batches=batches,
                                  full=full, panels=panels, review=review, uses_set=uses_set))
        except (OSError, ValueError, TypeError, KeyError, ModelError):
            errors.append(folder.name)
    development = []
    for path in sorted(workspace_path("workbench/development").glob("*.json"), reverse=True):
        if path.resolve() != path:
            continue
        try:
            record = read_json(path)
            times = {k: datetime.fromisoformat(record[k]).isoformat() for k in ("start", "end")}
            counts = {k: int(record[k]) for k in ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")}
            development.append(dict(**times, **counts, elapsed_s=float(record["elapsed_s"])))
        except (ValueError, TypeError, KeyError, OverflowError):
            errors.append(path.name)
    return dict(studies=studies, campaigns=campaigns, development=development, errors=errors)
