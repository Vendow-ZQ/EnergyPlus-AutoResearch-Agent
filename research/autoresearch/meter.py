"""Read campaign timings from receipts. Parallel work contributes once to wall time."""
from collections import defaultdict
from datetime import UTC, datetime
import json

from ..research_job import optional
from ..usage import aggregate_requests


def usage(path, status, baseline=None):
    rows = defaultdict(list)
    runs_by_id = defaultdict(list)
    reflections = defaultdict(list)
    pauses = []
    started = None
    now = datetime.now(UTC).timestamp()
    log = path/"events.jsonl"
    if log.is_file() and not log.is_symlink():
        with log.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                event = json.loads(line)
                stage = event["stage"]
                time = datetime.fromisoformat(event["time"]).timestamp()
                name = event["title"]
                if name == "paused":
                    started = time
                elif name == "resumed" and started is not None:
                    pauses.append((started, time))
                    started = None
                entry = (time, name, event)
                rows[(stage, "", 0)].append(entry)
                if key := event.get("reflection"):
                    reflections[key].append(entry)
                if event.get("run") and event.get("batch"):
                    runs_by_id[event["batch"],event.get("round",0),event["run"]].append(entry)
                if key := event.get("batch"):
                    rows[(stage, key, 0)].append(entry)
                    if number := event.get("round"):
                        rows[(stage, key, number)].append(entry)
    if started is not None:
        pauses.append((started, now))

    def elapsed(a, b):
        return max(0, b-a-sum(max(0, min(end,b)-max(begin,a)) for begin,end in pauses))

    def summarize(events, ongoing=False):
        runs = {}
        sim = {}
        requests = []
        retries = 0
        duration = 0
        start = None
        models = {}
        for time, name, event in events:
            if start is None:
                start = time
            scope = event.get("reflection", "")
            if name == "model_start":
                models[scope] = time
            elif name == "model_end":
                model_open = models.pop(scope, None)
                if model_open is not None:
                    ms = round(elapsed(model_open, time)*1000)
                    event = dict(event, duration_ms=min(event.get("duration_ms",ms), ms))
                requests.append(event)
            elif name == "model_retry":
                retries += 1
            elif "run" in event:
                key = (event["batch"], event["run"])
                if name == "simulate":
                    runs[key] = time
                elif key in runs:
                    sim[key] = round(1000 * (time-runs.pop(key)))
            if not event.get("batch") and name in {"failed", "save_research_agenda", "design_experiments",
                                                   "completed", "cancelled"}:
                duration += elapsed(start, time)
                start = None
        for model_open in models.values():
            end = now if ongoing else events[-1][0]
            requests.append(dict(duration_ms=round(elapsed(model_open, end)*1000)))
        if start is not None:
            last, name, _ = events[-1]
            duration += elapsed(start, now if ongoing and name not in {"round_complete", "batch_end"} else last)
        if ongoing:
            sim.update({key: round((now-started)*1000) for key,started in runs.items()})
        return duration, requests, retries, sum(sim.values())

    def counts(duration, requests, retries, sim):
        return dict(elapsed_s=duration, **aggregate_requests(dict(model_requests=requests,
                    model_retries=retries, simulation_observed_ms={0: sim})))

    totals = [0, [], 0, 0]
    detail = []
    job = optional(path/"stage.json")
    live = status in ("running", "queued", "stopping", "paused", "planning", "designing")
    for (stage, batch, number), events in rows.items():
        ongoing = live and (stage == "executor" if (path/"result.json").exists() else
                            stage == ("planner" if job.get("phase") == "planning" else "orchestrator"))
        duration, calls, retries, sim = summarize(events, ongoing)
        if not batch:
            # Older campaigns only saved a provider's final counters in the stage artifact.
            if stage in ("planner", "orchestrator") and not calls:
                planning = stage == "planner"
                data = optional(path/("agenda.json" if planning else "program.json"))
                usage = data.get("planner_usage" if planning else "designer_usage")
                request = (data if planning else optional(path/"agenda.json")).get("request", {})
                if usage or (request.get("profile") and request["profile"] != "local"):
                    calls.append(dict(usage=usage))
            if stage == "planner":
                if any(n == "prepare" for _, n, _ in events):
                    if baseline:
                        sim += round((baseline.get("simulation_s") or 0) * 1000)
                        detail.append(dict(baseline, stage="baseline", batch="", round=0))
                elif any(n == "baseline_ready" for _, n, _ in events):
                    detail.append(dict(stage="baseline", batch="", round=0, reused=True, **counts(0, [], 0, 0)))
            totals[0] += duration
            totals[1].extend(calls)
            totals[2] += retries
            totals[3] += sim
        detail.append(dict(stage=stage, batch=batch, round=number, **counts(duration, calls, retries, sim)))
    detail.sort(key=lambda r: (["planner", "baseline", "orchestrator", "executor"].index(r["stage"]),
                               r["batch"], r["round"]))
    def summary(events, ongoing):
        return counts(*summarize(events, ongoing))

    individual = [dict(batch=b, round=n, run=k, **summary(entries, live and entries[-1][1]=="simulate"))
                  for (b,n,k),entries in runs_by_id.items()]
    reviews = {key:summary(entries, live and entries[-1][1]!="model_end")
               for key,entries in reflections.items()}
    return dict(rows=detail, runs=individual, reflections=reviews, **counts(*totals))


def combine(parts):
    """Add disjoint stages or versions, never batch wall times from parallel branches."""
    parts = [p for p in parts if p]
    def known(key):
        values = [p[key] for p in parts if p.get(key) is not None and p.get("requests")]
        return sum(values) if values else None
    result = {k:sum(p.get(k,0) for p in parts) for k in
              ("requests","coverage","estimated_calls","retries","elapsed_s","model_s","simulation_s")}
    result.update({k:known(k) for k in ("total","input","output","cached_input")})
    if result["estimated_calls"]:
        result["estimated_totals"] = {
            k:sum((p.get("estimated_totals") or p).get(k) or 0 for p in parts
                  if p.get("coverage") or p.get("estimated_calls"))
            for k in ("input","output","total")}
    return result if parts else None
