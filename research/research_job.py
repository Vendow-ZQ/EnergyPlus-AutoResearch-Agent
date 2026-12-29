"""One fixed, four-row research session per submission. Never advance the source batch."""
from datetime import datetime, timezone
from pathlib import Path
import json
import re
from sys import argv
from uuid import UUID, uuid4

from .. import workspace
from ..energyplus.building_scope import grouped
from ..energyplus.catalog import ModelError, read_json
from ..energyplus.openstudio import resolve_openstudio
from ..energyplus.run_state import read_run_status
from ..energyplus.simulation import RunCancelled, launch_worker, wait_for_worker
from ..workspace import candidate_lock, display_path, workspace_path
from .autoresearch import DesignBatch, FixedPlanner, ResearchIntent, RunReceipt, RunSpec, run_research
from .autoresearch.native import native_orchestrator
from .physics_matrix import GLASS, ROOF
from .store import require_visible_study, save_json, study_path


def root(study):
    require_visible_study(study_path(study))
    return workspace_path(f"workbench/autoresearch/{study}")


def validate(state, contract, request):
    case = contract["case"]
    if (state.get("kind") != "outage" or state.get("baseline_status") != "ready"
            or state["status"] not in {"ready", "paused", "completed", "cancelled"}
            or case.get("resilience_index") != "SET" or case.get("annual") or not case.get("zones")
            or case.get("feedback") == "masked" or contract.get("measure_scope") != "whole_building"):
        raise ModelError("请使用基准就绪、完整反馈、按热区评价的整栋纯断电 SET 批次。")
    if (set(request) != {"hypothesis", "glass", "roof", "minutes", "workers"}
            or not isinstance(request["hypothesis"], str) or not 1 <= len(request["hypothesis"].strip()) <= 500
            or type(request["minutes"]) is not int or request["minutes"] not in (1, 10)
            or type(request["workers"]) is not int or request["workers"] not in (1, 2, 3, 4)):
        raise ModelError("请填写研究假设、仿真步长和并发数。")
    options = {o["id"]: o["type"] for o in contract["candidates"] if grouped(o)}
    for key, factor in (("glass", GLASS), ("roof", ROOF)):
        if not isinstance(request[key], str) or options.get(request[key]) != factor:
            raise ModelError("请从冻结清单各选择一项整栋外窗和屋面措施。")


def submit(study, request):
    source = study_path(study)
    directory = root(study)
    with candidate_lock(source, blocking=False) as lock:
        require_visible_study(source)
        validate(read_json(source / "state.json"), read_json(source / "contract.json"), request)
        executable = resolve_openstudio()
        session = uuid4().hex
        job = directory / session
        job.mkdir(parents=True)
        result = dict(session=session, request=request, created=datetime.now(timezone.utc).isoformat())
        worker = launch_worker(job, result, "agent.research.research_job", [study, session], executable,
                               extra_fds=(lock.fileno(),))
        wait_for_worker(worker, 0, job)
        return session


def stop(study, session):
    if not isinstance(session, str) or not re.fullmatch("[0-9a-f]{32}", session):
        raise ModelError("请选择研究会话。")
    job = workspace_path(display_path(root(study) / session))
    if read_run_status(job)["status"] not in {"queued", "running"}:
        raise ModelError("该研究会话已结束。")
    (job / "stop").touch()


def work(study, session):
    job = root(study) / session
    path = job / "result.json"
    result = read_json(path)
    request = result["request"]
    save_json(path, dict(result, status="running"))
    try:
        glass, roof = request["glass"], request["roof"]
        intent = ResearchIntent(hypothesis=request["hypothesis"], factors=(GLASS, ROOF), max_runs=4,
                                evidence_required="同条件原状、仅外窗、仅屋面与联合改造的 SET 评分。",
                                limitations="仅限所选热区、断电事件与步长。",
                                next_step="核对四项回执，再比较相对原状的变化与交互。")
        plan = DesignBatch(method="factorial", rows=((), (glass,), (roof,), (glass, roof)))
        coordinator = native_orchestrator(study, [glass, roof], design=lambda *_: plan, budget=4,
                                          minutes=request["minutes"], workers=request["workers"],
                                          cancel_file=job / "stop", session=UUID(session))
        outcome = run_research("外窗与屋面交互对照", FixedPlanner((intent,)), coordinator, max_rounds=1)
        evidence = outcome.context.history[0]
        result["status"] = ("cancelled" if outcome.stop.reason == "cancelled" else
                            "failed" if evidence.unverified or evidence.rejection else "completed")
    except RunCancelled:
        result["status"] = "cancelled"
    except Exception as error:
        result.update(status="failed", error=str(error) or type(error).__name__)
        raise
    finally:
        save_json(path, result)


def optional(path):
    return read_json(path) if path.is_file() and not path.is_symlink() else {}


def round_view(folder, protocol):
    plan = optional(folder / "plan.json")
    evidence = optional(folder / "evidence.json")
    tasks = []
    for task in plan.get("tasks", []):
        spec = RunSpec.model_validate_json(json.dumps(task))
        if spec.scope.model_dump() != protocol["scope"]:
            raise ModelError("实验行与会话协议不符。")
        record = folder / (spec.run_id + ".json")
        row = dict(id=spec.run_id, options=spec.options, status="pending")
        if record.is_file() and not record.is_symlink():
            receipt = RunReceipt.model_validate_json(record.read_bytes())
            if receipt.spec != spec:
                raise ModelError("回执与设计行不符。")
            row.update(receipt.model_dump(exclude={"spec"}))
        tasks.append(row)
    intent = optional(folder / "intent.json")
    interaction = None
    if evidence:
        verified = [dict(run_id=r["id"], options=list(r["options"]), set_score=r["set_score"])
                    for r in tasks if r["status"] == "verified"]
        unverified = [r["id"] for r in tasks if r["status"] != "verified"]
        if (intent != evidence["intent"] or verified != evidence["observations"]
                or unverified != evidence["unverified"] or len(tasks) != evidence["spent"]
                or any(r["status"] == "pending" for r in tasks)
                or (plan and plan["remaining"] != evidence["remaining"])):
            raise ModelError("回执与整轮证据不符。")
        # Only a complete, matched, two-factor contrast supports a score interaction.
        if len(verified) == len(tasks) == 4 and not evidence.get("rejection"):
            scores = {frozenset(row["options"]): row["set_score"] for row in verified}
            pair = next((ids for ids in scores if len(ids) == 2), None)
            if (pair and {protocol["options"][i] for i in pair} == {GLASS, ROOF}
                    and frozenset() in scores and all(frozenset([i]) in scores for i in pair)):
                interaction = scores[pair] + scores[frozenset()] - sum(scores[frozenset([i])] for i in pair)
    return dict(number=int(folder.name[6:]), intent=intent, tasks=tasks, interaction=interaction,
                method=plan.get("method"), remaining=plan.get("remaining", evidence.get("remaining")),
                settled=bool(evidence), rejection=evidence.get("rejection"))


def sessions(study, selected=None):
    items = []
    for job in root(study).glob("*"):
        if not re.fullmatch("[0-9a-f]{32}", job.name) or job.is_symlink() or not job.is_dir():
            continue
        ledger = job / "ledger"
        if ledger.is_symlink():
            continue
        try:
            web = (job / "result.json").is_file()
            if web and (job / "result.json").is_symlink():
                continue
            state = read_run_status(job) if web else {}
            research = optional(ledger / "research.json")
            stop_reason = optional(ledger / "stop.json").get("reason")
            status = state.get("status", "settled" if stop_reason else "unsettled")
            if status in {"running", "queued"} and (job / "stop").exists():
                status = "stopping"
            created = state.get("created") or datetime.fromtimestamp(
                (ledger / "protocol.json").stat().st_mtime, timezone.utc).isoformat()
            items.append(dict(id=job.name, created=created, status=status, web=web, goal=research.get("goal"),
                              masked=research.get("masked"), reason=stop_reason, error=state.get("error"),
                              request=state.get("request")))
        except (ValueError, KeyError, OSError):
            items.append(dict(id=job.name, created="", status="unreadable", web=False))
    items.sort(key=lambda item: item["created"], reverse=True)
    current = next((item for item in items if item["id"] == selected), items[0] if items else None)
    response = dict(sessions=items, current=current, rounds=[])
    if current and current["status"] != "unreadable":
        ledger = root(study) / current["id"] / "ledger"
        try:
            protocol = optional(ledger / "protocol.json")
            if protocol and protocol["scope"]["study_id"] != study:
                raise ModelError("会话与批次不符。")
            rounds = [round_view(folder, protocol) for folder in ledger.glob("round-*")
                      if re.fullmatch("round-[1-9][0-9]*", folder.name) and not folder.is_symlink()]
            response.update(protocol=protocol, rounds=sorted(rounds, key=lambda row: row["number"]))
        except (ValueError, KeyError, OSError, TypeError):
            response["error"] = "研究记录不完整或与协议不符，请检查本地账本。"
    return response


if __name__ == "__main__":
    workspace.AGENT_ROOT = Path(argv[1]).resolve()
    work(*argv[2:])
