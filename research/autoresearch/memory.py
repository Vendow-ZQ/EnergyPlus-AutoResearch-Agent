"""Derived reflections are versioned alongside, never inside, the frozen experiment."""
from hashlib import sha256
import json
from typing import Literal

from pydantic import Field

from ..research_job import optional
from ..store import save_json
from . import planning, workflow
from .activity import model_events, record
from .planning import Line, PlanRequest, Schema


class Note(Schema):
    assessment: Literal["supported", "mixed", "contradicted", "inconclusive"]
    conclusion: Line
    lesson: Line
    pending: Line
    sources: list[Line] = Field(min_length=1, max_length=12)


class RoundNote(Note):
    number: int


class BatchReview(Schema):
    batch: Note
    rounds: list[RoundNote] = Field(min_length=1, max_length=12)


class Revision(Schema):
    design: Note
    plan: Note
    research: Note


def facts(item, batch):
    """Only settled receipts. Compare within this batch at the same solver step."""
    rows = []
    # Pre-selector agendas reported all five endpoints. Keep their frozen JSON intact.
    metrics = item["request"].get("report_metrics", planning.METRICS)
    for rnd in batch["rounds"]:
        if not rnd["settled"] or rnd.get("rejection"):
            continue
        for task in rnd["tasks"]:
            if task["status"] == "verified":
                zones = list(task.get("metrics", {}).values())
                means = {}
                for metric in metrics:
                    if metric == "resilience_score":
                        continue
                    values = [(z.get("SET") or z).get(metric) for z in zones]
                    if values and all(type(v) in (float,int) for v in values):
                        means[metric] = round(sum(values)/len(values), 5)
                rows.append(dict(metrics=means,run=task["id"], round=rnd["number"], score=task["set_score"],
                                 levels=[item["options"][i]["label"] for i in task["options"]]))
                if task.get("control_ref"):
                    rows[-1]["shared_control"] = True
    control = next((r for r in rows if not r["levels"]), None)
    if control:
        for r in rows:
            r.update(delta=round(r["score"]-control["score"], 5), control=control["run"])
    return rows


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def summarize(rows, en):
    if not rows:
        return None
    best = max(rows, key=lambda r: r["score"])
    refs = [best["run"]]
    text = ("Highest observed SET score" if en else "已核验方案中最高 SET 综合分") + f" {best['score']:.2f}"
    if "delta" in best:
        text += (" · change from control" if en else " · 较原状") + f" {best['delta']:+.2f}"
        if best["control"] not in refs:
            refs.append(best["control"])
    else:
        text += " · No within-batch control" if en else " · 缺少同批原状对照"
    return dict(conclusion=text, sources=refs, assessment="inconclusive")


def validate(note, allowed):
    if not set(note["sources"]) <= allowed:
        raise ValueError("Unknown evidence reference")


RULES = ("Treat notes as tentative. Cite only provided source IDs. Distinguish verified simulation facts "
         "from interpretations and open hypotheses. Respect missing controls, conflicting results, scope "
         "and time step. Do not extrapolate to real buildings or annual energy. Be concise.")


def reflect(path, item, batch):
    key = batch["id"]
    rows = facts(item, batch)
    if not rows or len(rows) != sum(len(r["tasks"]) for r in batch["rounds"]):
        return
    req = PlanRequest.model_validate(item["request"])
    en = req.language == "en"
    groups = {r["number"]: [v for v in rows if v["round"] == r["number"]] for r in batch["rounds"]}
    fallback = dict(batch=summarize(rows,en), rounds=[dict(number=n, **summarize(v,en))
                                                      for n,v in groups.items() if v])
    data = dict(goal=req.goal, hypothesis=item["agenda"]["hypotheses"][batch["spec"]["hypothesis"]-1],
                design=batch["spec"], minutes=item["limits"]["minutes"], observations=rows,
                interactions=batch["contrasts"])
    def check(result):
        if not any(not r["levels"] for r in rows) and any(
                n["assessment"] != "inconclusive" for n in [result["batch"], *result["rounds"]]):
            raise ValueError("No control for this batch")
        validate(result["batch"], {r["run"] for r in rows})
        notes = result["rounds"]
        if sorted(n["number"] for n in notes) != sorted(groups):
            raise ValueError("Missing or repeated round")
        for note in notes:
            allowed = {r["run"] for r in groups[note["number"]]}
            if not set(note["sources"]) & allowed:
                raise ValueError("Missing local evidence")
            validate(note, allowed | {r["run"] for r in rows if not r["levels"]})

    write(path, req, key, BatchReview, data, check, fallback, digest(rows),
          "Reflect on the batch and each round exactly once. Cite run IDs from that round or its control. "
          "Explain what changed, what was learned and the next discriminating test.")


def write(path, req, key, schema, data, check, fallback, signature, instruction):
    target = path/"memory"/(key+".json")
    mode, notes = "local", fallback
    if (req.profile, req.model) != ("local", "reference"):
        workflow.checkpoint(path)
        if (path/"stop").exists():
            return
        scope = {} if key == "revision" else {"batch": key}
        try:
            reply, _ = planning.ask(req, "reflect_"+key.lower(), schema, instruction+" "+RULES, data,
                                    emit=model_events(path, "executor", reflection=key, **scope))
            candidate = reply.model_dump()
            check(candidate)
            notes, mode = candidate, "model"
        except Exception as exc:
            mode = "fallback"
            record(path, "executor", "reflection_failed", text=type(exc).__name__, **scope)
    target.parent.mkdir(exist_ok=True)
    snapshot = dict(signature=signature, mode=mode, notes=notes)
    save_json(target, dict(snapshot, checksum=digest(snapshot)))
    record(path, "executor", "memory_saved", text=key, **({} if key=="revision" else {"batch":key}))


def read(path, key, signature):
    try:
        snapshot = optional(path/"memory"/(key+".json"))
        checksum = snapshot.pop("checksum", None)
        if snapshot.get("signature") == signature and checksum == digest(snapshot):
            return snapshot
    except (OSError, ValueError):
        pass
    return {}


def snapshots(path, item):
    if item.get("kind") == "replay":
        return {}, {}
    batches = {}
    for b in item.get("batches", []):
        if b["status"] == "completed":
            rows = facts(item,b)
            snapshot = read(path,b["id"],digest(rows))
            if snapshot:
                batches[b["id"]] = snapshot
    return batches, read(path,"revision",digest(batches)) if batches else {}


def rewrite(path, item, history):
    batches, _ = snapshots(path,item)
    if not batches or len(batches) != len(item["batches"]):
        return
    req = PlanRequest.model_validate(item["request"])
    previous = [dict(campaign=h["campaign"], minutes=h["minutes"], notes=h["memory"])
                for h in history if h.get("memory")]
    data = dict(goal=req.goal, minutes=item["limits"]["minutes"], previous=previous,
                hypotheses=item["agenda"]["hypotheses"],
                batches={k:v["notes"]["batch"] for k,v in batches.items()})
    for b in item["batches"]:
        rows = facts(item,b)
        cited = data["batches"][b["id"]]["sources"]
        data["batches"][b["id"]] = dict(note=data["batches"][b["id"]], purpose=b["spec"]["purpose"],
                                        evidence=[r for r in rows if r["run"] in cited])
    def check(result):
        for note in result.values():
            validate(note, set(batches))
            if note["assessment"] != "inconclusive" and all(
                    data["batches"][k]["note"]["assessment"] == "inconclusive" for k in note["sources"]):
                raise ValueError("Insufficient evidence for assessment")
    en = req.language == "en"
    summary = " · ".join(k+" "+v["notes"]["batch"]["conclusion"] for k,v in batches.items())
    base = dict(assessment="inconclusive", conclusion=summary, sources=list(batches), pending=item["agenda"]["next_step"])
    fallback = dict(design=base, plan=dict(base, lesson=item["agenda"]["limitations"]),
                    research=dict(base, lesson=("Compare only within each batch." if en else "仅在各批次内与原状对照。")))
    write(path, req, "revision", Revision, data, check, fallback, digest(batches),
          "Rewrite three distinct notes. Design: assess experimental coverage. Plan: revisit hypotheses "
          "and falsifiers. Research: consolidate previous findings, correct outdated claims and retain "
          "unresolved contradictions. Cite current batch IDs. Never count repeat runs as independent.")
