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
from . import memory, workflow
from .activity import model_events, record
from .contracts import ResearchIntent
from .design import BatchSpec, DesignTool, Limits, catalog, propose
from .native import native_orchestrator
from .orchestrator import DesignBatch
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
        if result["status"] in ("queued", "running") and (path/"pause").exists():
            return "paused"
        return result["status"]
    if phase := workflow.generation_status(path):
        return phase
    return "designed" if (path/"program.json").exists() else "planned"


def listing(study):
    records = []
    for path in (research_job.root(study)/"campaigns").glob("*"):
        if not re.fullmatch("[a-f0-9]{32}", path.name) or not path.is_dir() or path.is_symlink():
            continue
        meta = workflow.metadata(path)
        item = meta or research_job.optional(path/"agenda.json")
        if not item:
            continue
        name = item.get("name") or workflow.title("", item["created"], item["request"].get("language"))
        records.append(dict(id=path.name, study=study, goal=item["request"]["goal"], name=name,
                            family=meta.get("family", path.name), kind=meta.get("kind", "plan"),
                            plan_id=meta.get("plan_id", path.name),
                            created=item["created"], status=status(path), parent=meta.get("parent"),
                            source_batch=meta.get("source_batch"), source_round=meta.get("source_round"),
                            has_plan=(path/"agenda.json").exists(), has_design=(path/"program.json").exists()))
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


def view(study, identity, *, only_batch=None):
    path = folder(study, identity)
    state = status(path)
    item = research_job.optional(path/"agenda.json") or read_json(path/"research.json")
    job = research_job.optional(path/"stage.json")
    meta = workflow.metadata(path)
    item.update(name=meta.get("name") or workflow.title("", item["created"], item["request"].get("language")),
                family=meta.get("family", identity), parent=meta.get("parent"), kind=meta.get("kind", "plan"),
                status=state, phase="execution" if (path/"result.json").exists() else job.get("phase"),
                preparing=job.get("preparing", False), error=research_job.optional(path/"result.json").get("error")
                or job.get("error"))
    if "agenda" not in item:
        return item
    if job.get("phase") == "designing":
        item["design_settings"] = job["arguments"]
    program = research_job.optional(path/"program.json")
    item.update(program)
    if "scoring" not in item:
        item["scoring"] = read_json(study_path(study)/"contract.json")["score_method"]
    for batch in item.get("batches", []):
        if only_batch and batch["id"] != only_batch:
            continue
        session = batch["session"]
        ledger = research_job.root(study)/session/"ledger"
        if not (ledger/"protocol.json").is_file():
            state = item["status"]
            batch.update(rounds=[], status="queued" if state in ("queued", "running", "paused") else
                         state if state in ("cancelled", "interrupted", "failed") else "pending")
            continue
        data = research_job.sessions(study, session)
        if (data.get("error") or not data["current"] or data["current"]["id"] != session
                or data["protocol"]["scope"]["contract_sha256"] != item["digest"]):
            raise ModelError("实验批次、契约或回执不匹配。")
        batch.update(rounds=data["rounds"], status=data["current"]["reason"] or "running")
        if item["status"] in ("interrupted", "failed", "cancelled", "paused") and batch["status"] == "running":
            batch["status"] = item["status"]
        for rnd in batch["rounds"]:
            if not rnd["settled"]:
                rnd["status"] = batch["status"]
            for i, task in enumerate(rnd["tasks"], 1):
                task["design"] = f"D{i:02d}"
                start = research_job.optional(ledger / f"round-{rnd['number']}" / (task["id"] + ".start.json"))
                if start:
                    task.update(started=start["started"])
                    if task["status"] == "pending" and batch["status"] in {"running", "paused"}:
                        task["status"] = "running"
                if task["status"] == "verified":
                    artifact = workspace_path(task["artifact"])
                    if artifact != ledger.parent/"artifacts"/(task["id"]+".json"):
                        raise ModelError("实验产物路径与任务不符。")
                    row = read_json(artifact)
                    if row["scores"]["SET"] != task["set_score"] or list(task["options"]) != row["options"]:
                        raise ModelError("实验产物与回执不符。")
                    if not task["options"] and batch.get("control_ref"):
                        if (row.get("control_ref") != batch["control_ref"] or row.get("cache_hit") is not True
                                or row["inputs"]["in.idf"] != item["baseline"]["geometry"]["idf_sha256"]
                                or row["audit"]["interval_minutes"] != item["limits"]["minutes"]
                                or task["set_score"] != item["baseline"]["score"]):
                            raise ModelError("共享原状与本次研究的基准不匹配。")
                        task["control_ref"] = row["control_ref"]
                    task.update(metrics=row["metrics"]["zones"], audit=row["audit"], elapsed=row.get("elapsed_s"))
                    if task["metrics"]:
                        scores = resilience_score(task["metrics"], "SET", item["scoring"])
                        for zone, score in scores["zones"].items():
                            task["metrics"][zone]["score"] = score["score"]
        batch["contrasts"] = contrasts(batch["rounds"])
    return item


def recall(study, digest, grants, family=None, parent=None):
    """Only settled, verified observations from the same study and allowed factors."""
    records = []
    rows = sorted(listing(study), key=lambda r: r["id"] != parent)
    for row in rows:
        if row["kind"] == "replay" or (family and row["family"] != family):
            continue
        if row["status"] != "completed":
            continue
        item = view(study, row["id"])
        if item["digest"] != digest or not set(item["request"]["grants"]) <= set(grants):
            continue
        observations, tested = [], set()
        shared_control_seen = False
        for b in item["batches"]:
            for rnd in b["rounds"]:
                if not rnd["settled"]:
                    continue
                for r in rnd["tasks"]:
                    if r["status"] == "verified":
                        if r.get("control_ref"):
                            if shared_control_seen:
                                continue
                            shared_control_seen = True
                        tested.update(item["options"][i]["factor"] for i in r["options"])
                        observations.append(dict(batch=b["id"], hypothesis=b["spec"]["hypothesis"],
                                                 round=rnd["number"], run=r["id"], set_score=r["set_score"],
                                                 levels=[item["options"][i]["label"] for i in r["options"]]))
        if observations:
            _, revision = memory.snapshots(folder(study,row["id"]), item)
            records.append(dict(campaign=row["id"], memory=revision.get("notes"), tested=sorted(tested), minutes=item["limits"]["minutes"],
                                goal=row["goal"], prior_hypotheses=item["agenda"]["hypotheses"],
                                contrasts=[dict(batch=b["id"], pairs=b["contrasts"][:8]) for b in item["batches"]],
                                observations=observations[:32], total=len(observations)))
        if len(records) == 3:
            break
    if parent and not any(h["campaign"] == parent for h in records):
        prior = research_job.optional(folder(study, parent)/"agenda.json")
        if prior and prior["digest"] == digest and set(prior["request"]["grants"]) <= set(grants):
            records.insert(0, dict(campaign=parent, tested=[], goal=prior["request"]["goal"],
                                   prior_hypotheses=prior["agenda"]["hypotheses"],
                                   next_step=prior["agenda"]["next_step"], observations=[], total=0))
    return records


def create(study, values, identity=None, *, prepared=False):
    request = PlanRequest.model_validate(values)
    path = folder(study, uuid4().hex if identity is None else identity)
    if not prepared:
        path.mkdir(parents=True)
    record(path, "planner", "verify_baseline", kind="tool", payload={"study": study})
    env = baseline(study, verify=True)
    record(path, "planner", "baseline_ready", kind="observe", payload=dict(score=env["score"], zones=env["zones"]))
    meta = workflow.metadata(path)
    history = recall(study, env["digest"], request.grants, meta.get("family"), meta.get("parent")) if request.use_memory else []
    record(path, "planner", "recall", kind="observe", payload=dict(sources=[h["campaign"] for h in history]))
    record(path, "planner", "plan", kind="plan", text=request.goal, payload=request.model_dump())
    workflow.checkpoint(path)
    agenda, usage = plan(request, env, history, emit=model_events(path, "planner"))
    for i, h in enumerate(agenda.hypotheses, 1):
        validate_factors(h.factors, request.grants, source=f"模型假设 H{i}")
    frozen = read_json(study_path(study)/"contract.json")
    options = catalog(frozen, request.grants)
    snapshot = dict(id=path.name, created=datetime.now(UTC).isoformat(), request=request.model_dump(),
                    study=study, digest=env["digest"], baseline=env, agenda=agenda.model_dump(),
                    history=history, options=options, planner_usage=usage, scoring=frozen["score_method"])
    workflow.checkpoint(path)
    save_json(path/"agenda.json", snapshot)
    record(path, "planner", "save_research_agenda", kind="observe", text=agenda.objective,
           payload=dict(agenda=agenda.model_dump(), usage=usage))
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
    validate_factors(question.factors, item["request"]["grants"], source=f"模型假设 H{spec.hypothesis}")
    return DesignTool(spec, question, item["options"], limits, limits.seed + number)


def design(study, identity, values):
    path = folder(study, identity)
    if (path/"program.json").exists() or (path/"result.json").exists():
        raise ModelError("该计划已锁定设计，请新建研究计划。")
    limits = Limits.model_validate(values)
    record(path, "orchestrator", "validate_agenda", kind="tool", payload=limits.model_dump())
    item, request, agenda = checked(path, study)
    record(path, "orchestrator", "design", kind="plan", text=request.model)
    workflow.checkpoint(path)
    history = item["history"]
    meta = workflow.metadata(path)
    if meta.get("kind") == "design":
        history = recall(study, item["digest"], request.grants, meta["family"], meta["parent"])
        record(path, "orchestrator", "recall", kind="observe", payload=dict(sources=[h["campaign"] for h in history]))
    program, usage = propose(request, agenda, item["options"], limits, history,
                             emit=model_events(path, "orchestrator"))
    if len(program.batches) != limits.batches:
        raise ModelError("模型返回的批次数与预算不符。")
    base = read_json(study_path(study)/"state.json").get("baseline", {})
    interval = base.get("run_result", {}).get("audit", {}).get("interval_minutes")
    batches = []
    for n, spec in enumerate(program.batches):
        tool = bind(item, agenda, spec, limits, n)
        batches.append(dict(id=f"B{n+1:02d}", session=uuid4().hex, spec=spec.model_dump(), seed=tool.seed,
                            rounds_limit=tool.limits.rounds, width=tool.limits.width,
                            preview=tool.preview(), budget=tool.capacity))
        if interval == limits.minutes and base.get("run"):
            batches[-1]["control_ref"] = base["run"]
    workflow.checkpoint(path)
    save_json(path/"program.json", dict(batches=batches, limits=limits.model_dump(), designer_usage=usage,
                                        design_sources=[h["campaign"] for h in history],
                                        agenda_sha256=fingerprint(path/"agenda.json")))
    record(path, "orchestrator", "design_experiments", kind="observe", payload=dict(batches=batches, usage=usage))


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
    workflow.checkpoint(path)
    tool = bind(item, agenda, spec, limits, batch.get("original_index", n))
    if tool.seed != batch["seed"]:
        raise ModelError("采样种子与已确认契约不符。")
    replay = batch.get("replay")
    if replay:
        frozen = DesignBatch(method="replay", rows=tuple(tuple(row) for row in replay))
        if len(replay) > tool.limits.width or len(replay) != batch["budget"]:
            raise ModelError("重跑方案超出授权。")
    elif [list(r) for r in tool.preview()] != batch["preview"] or batch["budget"] != tool.capacity:
        raise ModelError("首轮设计或预算与已确认契约不符。")
    if (path/"stop").exists():
        return "cancelled"
    question = agenda.hypotheses[spec.hypothesis - 1]
    control_ref = batch.get("control_ref")
    arm = native_orchestrator(study, tool.ids, design=tool, budget=batch["budget"], minutes=limits.minutes,
                              workers=limits.workers // limits.parallel, cancel_file=path/"stop",
                              control_ref=control_ref,
                              single_factor=not set(spec.factors) <= set(NATIVE), session=UUID(batch["session"]))
    save_json(arm.folder/"research.json", dict(goal=spec.purpose, campaign=path.name, batch=batch["id"], masked=False))

    def report(name, **data):
        if name == "simulate" and control_ref and not data["payload"]["options"]:
            name = "reuse_control"
            data["payload"]["control_ref"] = control_ref
        record(path, "executor", name, batch=batch["id"], **data)

    arm.report = report
    arm.before_run = lambda: workflow.checkpoint(path)
    if replay:
        arm.design = lambda intent, state: frozen
    report("batch_start", payload=spec.model_dump())
    reason = "completed"
    for _ in range(1 if replay else tool.limits.rounds):
        workflow.checkpoint(path)
        if (path/"stop").exists():
            reason = "cancelled"
            break
        if not arm.state.remaining:
            break
        intent = ResearchIntent(hypothesis=question.statement, evidence_required=spec.expected,
                                limitations=agenda.limitations, next_step=agenda.next_step,
                                factors=tuple(spec.factors), max_runs=min(arm.state.remaining, tool.limits.width))
        evidence = arm.conduct(intent)
        report("round_complete", kind="observe", round=arm.round_number, payload=evidence.model_dump())
        if arm.cancelled or evidence.unverified or evidence.rejection:
            reason = "cancelled" if arm.cancelled else "failed"
            break
    workflow.checkpoint(path)
    save_json(arm.folder/"stop.json", dict(reason=reason))
    if reason == "completed" and workflow.metadata(path).get("kind") != "replay":
        try:
            verified = view(study, path.name, only_batch=batch["id"])
            memory.reflect(path, verified, next(b for b in verified["batches"] if b["id"] == batch["id"]))
        except Exception as exc:
            report("reflection_failed", text=type(exc).__name__)
    report("batch_end", status=reason)
    return reason


def work(study, identity):
    path = folder(study, identity)
    result = read_json(path/"result.json")
    save_json(path/"result.json", dict(result, status="running"))
    record(path, "executor", "running")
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
        meta = workflow.metadata(path)
        if result["status"] == "completed" and meta.get("kind") != "replay" and not (path/"stop").exists():
            try:
                previous = recall(study, item["digest"], item["request"]["grants"],
                                  meta.get("family", identity), meta.get("parent")) if item["request"]["use_memory"] else []
                memory.rewrite(path, view(study, identity), previous)
            except Exception as exc:
                record(path, "executor", "reflection_failed", text=type(exc).__name__)
    except RunCancelled:
        result["status"] = "cancelled"
    except Exception as error:
        result.update(status="failed", error=str(error) or "执行失败")
    finally:
        save_json(path/"result.json", result)
        record(path, "executor", result["status"], text=result.get("error", ""))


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
    if op in ("start_plan", "start_design"):
        identity = workflow.start(study, values)
    elif op in ("pause", "resume"):
        path = folder(study, identity)
        phase = status(path)
        if (op == "pause" and phase not in {"planning", "designing", "running", "queued"}
                or op == "resume" and phase != "paused"):
            raise ModelError("任务状态已变化，请刷新。")
        stage = "executor" if (path/"result.json").exists() else (
            "planner" if read_json(path/"stage.json")["phase"] == "planning" else "orchestrator")
        if op == "pause":
            (path/"pause").touch()
        else:
            (path/"pause").unlink(missing_ok=True)
        record(path, stage, "paused" if op == "pause" else "resumed")
    elif op == "stop":
        path = folder(study, identity)
        if not (path/"result.json").exists() or status(path) not in ("running", "queued", "paused"):
            raise ModelError("该研究未运行。")
        (path/"stop").touch()
        record(path, "executor", "stopping")
    else:
        with candidate_lock(study_path(study), blocking=False) as lock:
            if op == "plan":
                identity = create(study, values.get("request"), values.get("trace"))
            elif op == "design":
                design(study, identity, values.get("limits"))
            elif op == "replay":
                identity = workflow.replay(study, identity, values, lock)
            elif op == "execute":
                launch(study, identity, lock, values.get("digest"))
            else:
                raise ModelError("未知研究操作。")
    return dashboard(study, identity)


if __name__ == "__main__":
    workspace.AGENT_ROOT = Path(argv[1]).resolve()
    work(*argv[2:])
