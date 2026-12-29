"""Campaign is the durable research unit. A prepared study is its immutable environment."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
import re
from sys import argv
from uuid import UUID, uuid4

from ... import workspace
from ...energyplus.catalog import ModelError, read_json
from ...energyplus.openstudio import resolve_openstudio
from ...energyplus.run_state import read_run_status
from ...energyplus.simulation import RunCancelled, launch_worker, wait_for_worker
from ...workspace import candidate_lock, fingerprint, workspace_path
from .. import research_job
from ..doe import NATIVE
from ..store import save_json, study_path
from ..study_scores import resilience_score
from .contracts import ResearchIntent
from .design import BatchSpec, DesignTool, Limits, catalog, propose
from .native import native_orchestrator
from .planning import Agenda, PlanRequest, baseline, plan, validate_factors


def folder(study, identity):
    if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity):
        raise ModelError("无效研究编号。")
    return workspace_path(f"workbench/autoresearch/{study}/campaigns/{identity}")


def status(path):
    if (path/"result.json").is_file():
        result = read_run_status(path)
        if result["status"] in ("queued", "running") and (path/"stop").exists():
            return "stopping"
        return result["status"]
    return "designed" if (path/"program.json").exists() else "planned"


def listing(study):
    records = []
    for file in (research_job.root(study)/"campaigns").glob("*/agenda.json"):
        path = folder(study, file.parent.name)
        item = read_json(path/"agenda.json")
        records.append(dict(id=path.name, goal=item["request"]["goal"], created=item["created"], status=status(path)))
    return sorted(records, key=lambda r: r["created"], reverse=True)


def contrasts(rounds):
    """Match exact levels across settled rounds of this batch only."""
    by_options = {frozenset(t["options"]): t for r in rounds if r["settled"]
                  for t in r["tasks"] if t["status"] == "verified"}
    results = []
    for ids, joint in by_options.items():
        if len(ids) != 2:
            continue
        a, b = joint["options"]
        required = [(), (a,), (b,)]
        missing = [key for key in required if frozenset(key) not in by_options]
        record = dict(run=joint["id"], options=[a,b], missing=missing)
        if not missing:
            base, left, right = [by_options[frozenset(key)] for key in required]
            record.update(controls=[t["id"] for t in (base, left, right)],
                          interaction=joint["set_score"] + base["set_score"] - left["set_score"] - right["set_score"])
        results.append(record)
    return results


def view(study, identity):
    path = folder(study, identity)
    item = read_json(path/"agenda.json")
    item.update(status=status(path), error=research_job.optional(path/"result.json").get("error"))
    program = research_job.optional(path/"program.json")
    item.update(program)
    if "scoring" not in item:
        item["scoring"] = read_json(study_path(study)/"contract.json")["score_method"]
    for batch in item.get("batches", []):
        session = batch["session"]
        ledger = research_job.root(study)/session/"ledger"
        if not (ledger/"protocol.json").is_file():
            batch.update(rounds=[], status="pending")
            continue
        data = research_job.sessions(study, session)
        if (data.get("error") or not data["current"] or data["current"]["id"] != session
                or data["protocol"]["scope"]["contract_sha256"] != item["digest"]):
            raise ModelError("实验批次、契约或回执不匹配。")
        batch.update(rounds=data["rounds"], status=data["current"]["reason"] or "running")
        if item["status"] in ("interrupted", "failed", "cancelled") and batch["status"] == "running":
            batch["status"] = item["status"]
        for rnd in batch["rounds"]:
            for i, task in enumerate(rnd["tasks"], 1):
                task["design"] = f"D{i:02d}"
                start = research_job.optional(ledger / f"round-{rnd['number']}" / (task["id"] + ".start.json"))
                if start:
                    task.update(started=start["started"])
                    if task["status"] == "pending" and batch["status"] == "running":
                        task["status"] = "running"
                if task["status"] == "verified":
                    artifact = workspace_path(task["artifact"])
                    if artifact != ledger.parent/"artifacts"/(task["id"]+".json"):
                        raise ModelError("实验产物路径与任务不符。")
                    row = read_json(artifact)
                    if row["scores"]["SET"] != task["set_score"] or list(task["options"]) != row["options"]:
                        raise ModelError("实验产物与回执不符。")
                    task.update(metrics=row["metrics"]["zones"], audit=row["audit"], elapsed=row.get("elapsed_s"))
                    if task["metrics"]:
                        scores = resilience_score(task["metrics"], "SET", item["scoring"])
                        for zone, score in scores["zones"].items():
                            task["metrics"][zone]["score"] = score["score"]
        batch["contrasts"] = contrasts(batch["rounds"])
    return item


def recall(study, digest, grants):
    """Only settled, verified observations from the same study and allowed factors."""
    records = []
    for row in listing(study):
        if row["status"] != "completed":
            continue
        item = view(study, row["id"])
        if item["digest"] != digest or not set(item["request"]["grants"]) <= set(grants):
            continue
        observations, tested = [], set()
        for b in item["batches"]:
            for rnd in b["rounds"]:
                if not rnd["settled"]:
                    continue
                for r in rnd["tasks"]:
                    if r["status"] == "verified":
                        tested.update(item["options"][i]["factor"] for i in r["options"])
                        observations.append(dict(batch=b["id"], hypothesis=b["spec"]["hypothesis"],
                                                 round=rnd["number"], run=r["id"], set_score=r["set_score"],
                                                 levels=[item["options"][i]["label"] for i in r["options"]]))
        if observations:
            records.append(dict(campaign=row["id"], tested=sorted(tested), minutes=item["limits"]["minutes"],
                                goal=row["goal"], prior_hypotheses=item["agenda"]["hypotheses"],
                                contrasts=[dict(batch=b["id"], pairs=b["contrasts"][:8]) for b in item["batches"]],
                                observations=observations[:32], total=len(observations)))
        if len(records) == 3:
            break
    return records


def create(study, values):
    request = PlanRequest.model_validate(values)
    env = baseline(study, verify=True)
    history = recall(study, env["digest"], request.grants) if request.use_memory else []
    agenda, usage = plan(request, env, history)
    for h in agenda.hypotheses:
        validate_factors(h.factors, request.grants)
    path = folder(study, uuid4().hex)
    path.mkdir(parents=True)
    frozen = read_json(study_path(study)/"contract.json")
    options = catalog(frozen, request.grants)
    record = dict(id=path.name, created=datetime.now(UTC).isoformat(), request=request.model_dump(),
                  study=study, digest=env["digest"], baseline=env, agenda=agenda.model_dump(),
                  history=history, options=options, planner_usage=usage, scoring=frozen["score_method"])
    save_json(path/"agenda.json", record)
    return path.name


def checked(path, study):
    item = read_json(path/"agenda.json")
    env = baseline(study, verify=True)
    if (item["study"] != study or item["digest"] != env["digest"]
            or item["baseline"]["geometry"]["idf_sha256"] != env["geometry"]["idf_sha256"]):
        raise ModelError("研究基准已变化，请重新规划。")
    request = PlanRequest.model_validate(item["request"])
    validate_factors(request.grants, [x["type"] for x in env["measures"] if x["enabled"]])
    options = catalog(read_json(study_path(study)/"contract.json"), request.grants)
    if options != item["options"] or item["baseline"] != env:
        raise ModelError("基准或授权候选已变化，请重新规划。")
    return item, request, Agenda.model_validate(item["agenda"])


def bind(item, agenda, spec, limits, number):
    if spec.hypothesis > len(agenda.hypotheses):
        raise ModelError("批次引用的假设不存在。")
    question = agenda.hypotheses[spec.hypothesis - 1]
    validate_factors(question.factors, item["request"]["grants"])
    return DesignTool(spec, question, item["options"], limits, limits.seed + number)


def design(study, identity, values):
    path = folder(study, identity)
    if status(path) != "planned":
        raise ModelError("该计划已锁定设计，请新建研究计划。")
    limits = Limits.model_validate(values)
    item, request, agenda = checked(path, study)
    program, usage = propose(request, agenda, item["options"], limits, item["history"])
    if len(program.batches) != limits.batches:
        raise ModelError("模型返回的批次数与预算不符。")
    batches = []
    for n, spec in enumerate(program.batches):
        tool = bind(item, agenda, spec, limits, n)
        batches.append(dict(id=f"B{n+1:02d}", session=uuid4().hex, spec=spec.model_dump(), seed=tool.seed,
                            rounds_limit=tool.limits.rounds, width=tool.limits.width,
                            preview=tool.preview(), budget=tool.capacity))
    save_json(path/"program.json", dict(batches=batches, limits=limits.model_dump(), designer_usage=usage,
                                        agenda_sha256=fingerprint(path/"agenda.json")))


def launch(study, identity, lock, digest):
    path = folder(study, identity)
    if status(path) != "designed" or digest != fingerprint(path/"program.json"):
        raise ModelError("设计未锁定、发生变化或已提交。")
    worker = launch_worker(path, dict(program_sha256=digest), "agent.research.autoresearch.campaign",
                           [study, identity], resolve_openstudio(), extra_fds=(lock.fileno(),))
    wait_for_worker(worker, 0, path)


def run_batch(study, path, item, agenda, limits, numbered):
    n, batch = numbered
    spec = BatchSpec.model_validate(batch["spec"])
    tool = bind(item, agenda, spec, limits, n)
    if [list(r) for r in tool.preview()] != batch["preview"] or batch["budget"] != tool.capacity:
        raise ModelError("首轮设计或预算与已确认契约不符。")
    if (path/"stop").exists():
        return "cancelled"
    question = agenda.hypotheses[spec.hypothesis - 1]
    arm = native_orchestrator(study, tool.ids, design=tool, budget=tool.capacity, minutes=limits.minutes,
                              workers=limits.workers // limits.parallel, cancel_file=path/"stop",
                              single_factor=not set(spec.factors) <= set(NATIVE), session=UUID(batch["session"]))
    save_json(arm.folder/"research.json", dict(goal=spec.purpose, campaign=path.name, batch=batch["id"], masked=False))
    reason = "completed"
    for _ in range(tool.limits.rounds):
        if (path/"stop").exists():
            reason = "cancelled"
            break
        if not arm.state.remaining:
            break
        intent = ResearchIntent(hypothesis=question.statement, evidence_required=spec.expected,
                                limitations=agenda.limitations, next_step=agenda.next_step,
                                factors=tuple(spec.factors), max_runs=min(arm.state.remaining, tool.limits.width))
        evidence = arm.conduct(intent)
        if arm.cancelled or evidence.unverified or evidence.rejection:
            reason = "cancelled" if arm.cancelled else "failed"
            break
    save_json(arm.folder/"stop.json", dict(reason=reason))
    return reason


def work(study, identity):
    path = folder(study, identity)
    result = read_json(path/"result.json")
    save_json(path/"result.json", dict(result, status="running"))
    try:
        program = read_json(path/"program.json")
        if (result["program_sha256"] != fingerprint(path/"program.json")
                or program["agenda_sha256"] != fingerprint(path/"agenda.json")):
            raise ModelError("研究计划或设计契约发生变化。")
        item, _, agenda = checked(path, study)
        limits = Limits.model_validate(program["limits"])
        with ThreadPoolExecutor(max_workers=limits.parallel) as pool:
            outcomes = list(pool.map(lambda pair: run_batch(study, path, item, agenda, limits, pair),
                                     enumerate(program["batches"])))
        result["status"] = "cancelled" if "cancelled" in outcomes else "failed" if "failed" in outcomes else "completed"
    except RunCancelled:
        result["status"] = "cancelled"
    except Exception as error:
        result.update(status="failed", error=str(error) or "执行失败")
    finally:
        save_json(path/"result.json", result)


def dashboard(study, selected=None):
    campaigns = listing(study)
    current = selected or (campaigns[0]["id"] if campaigns else None)
    item = view(study, current) if current else None
    if item and item.get("batches"):
        item["program_digest"] = fingerprint(folder(study, current)/"program.json")
    return dict(campaigns=campaigns, current=item)


def action(study, values):
    op = values.get("action")
    identity = values.get("campaign")
    research_job.root(study)
    if op == "stop":
        path = folder(study, identity)
        if status(path) not in ("running", "queued"):
            raise ModelError("该研究未运行。")
        (path/"stop").touch()
    else:
        with candidate_lock(study_path(study), blocking=False) as lock:
            if op == "plan":
                identity = create(study, values.get("request"))
            elif op == "design":
                design(study, identity, values.get("limits"))
            elif op == "execute":
                launch(study, identity, lock, values.get("digest"))
            else:
                raise ModelError("未知研究操作。")
    return dashboard(study, identity)


if __name__ == "__main__":
    workspace.AGENT_ROOT = Path(argv[1]).resolve()
    work(*argv[2:])
