"""Research identity, generation jobs and immutable branches of a study."""
from contextlib import ExitStack
from datetime import UTC, datetime
from threading import Thread
from time import sleep
from uuid import uuid4
import re

from ...energyplus.catalog import ModelError, read_json
from ...workspace import candidate_lock, fingerprint
from ..research_job import optional
from ..store import save_json, study_path
from .activity import record
from .design import Limits
from .planning import PlanRequest


def checkpoint(path):
    # Never suspend an EnergyPlus process or hold a streaming HTTP response open.
    while (path/"pause").exists() and not (path/"stop").exists():
        sleep(.15)


def generation_status(path):
    job = optional(path/"stage.json")
    if job.get("status") == "running":
        try:
            with candidate_lock(path, blocking=False):
                if optional(path/"stage.json").get("status") == "running":
                    return "interrupted"
        except BlockingIOError:
            return "paused" if (path/"pause").exists() else job["phase"]
    elif job.get("status") == "failed":
        return "failed"
    return None


def title(name, created, language):
    date = datetime.fromisoformat(created).astimezone().strftime("%Y%m%d")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not name:
        name = "Residential thermal resilience retrofits" if language == "en" else "住宅热韧性改造措施"
    if len(name) > 96 or not name.isprintable():
        raise ModelError("请使用 96 字以内的研究名称。")
    if re.search(r"\d{8}$", name):
        return name
    return name + (" " if name[-1].isascii() else "") + date


def metadata(item):
    return optional(item/"research.json")


def branch(study, parent, kind, *, name=None, request=None, **fields):
    from .campaign import folder
    created = datetime.now(UTC).isoformat()
    identity = uuid4().hex
    path = folder(study, identity)
    plan_id = identity
    if parent:
        prior = metadata(parent)
        item = optional(parent/"agenda.json") or prior
        if kind != "plan":
            plan_id = prior.get("plan_id", parent.name)
        request = request or item["request"]
        name = prior.get("name") or title("", item["created"], request.get("language"))
        family = prior.get("family", parent.name)
    else:
        name = title(name, created, request["language"])
        family = identity
    meta = dict(id=identity, study=study, name=name, family=family, plan_id=plan_id, created=created, kind=kind,
                parent=parent.name if parent else None, request=request, **fields)
    path.mkdir(parents=True)
    save_json(path/"research.json", meta)
    if kind != "plan":
        save_json(path/"agenda.json", dict(item, id=identity, created=created, planner_usage=None))
    return path


def start(study, values, *, prepare=False):
    """Reserve both locks before replying. The job survives tab changes and reloads."""
    from . import campaign
    from ..outage_study import OutageDriver
    source = study_path(study)
    phase = "planning" if values["action"] == "start_plan" else "designing"
    stage = "planner" if phase == "planning" else "orchestrator"
    parent = campaign.folder(study, values["campaign"]) if values.get("campaign") else None
    with ExitStack() as stack:
        stack.enter_context(candidate_lock(source, blocking=False))
        if phase == "planning":
            if parent:
                original = optional(parent/"agenda.json") or read_json(parent/"research.json")
                request = PlanRequest.model_validate(original["request"]).model_dump()
                request["use_memory"] = True
                if "goal" in values:
                    request["goal"] = values["goal"]
                request = PlanRequest.model_validate(request).model_dump()
                prepare = read_json(source/"state.json").get("baseline_status") in ("failed", "needed", "preparing")
            else:
                request = PlanRequest.model_validate(values.get("request")).model_dump()
            path = branch(study, parent, "plan", name=values.get("name"), request=request)
            arguments = request
        else:
            limits = Limits.model_validate(values.get("limits")).model_dump()
            if not parent or not (parent/"agenda.json").is_file():
                raise ModelError("请选择已完成的研究计划。")
            # A fresh design never mutates an already issued program or its receipts.
            path = branch(study, parent, "design") if (parent/"program.json").exists() else parent
            arguments = limits
        stack.enter_context(candidate_lock(path, blocking=False))
        (path/"pause").unlink(missing_ok=True)
        job = dict(phase=phase, status="running", arguments=arguments, preparing=prepare)
        save_json(path/"stage.json", job)
        record(path, stage, phase)
        locks = stack.pop_all()

    def run():
        with locks:
            try:
                checkpoint(path)
                if prepare:
                    record(path, stage, "prepare")
                    OutageDriver(source).drive(prepare_only=True)
                    job["preparing"] = False
                    save_json(path/"stage.json", job)
                    state = read_json(source/"state.json")
                    if state.get("baseline_status") != "ready":
                        raise ModelError(state.get("error") or "基准准备失败。")
                    checkpoint(path)
                if phase == "planning":
                    campaign.create(study, arguments, path.name, prepared=True)
                else:
                    campaign.design(study, path.name, arguments)
                job.update(status="completed")
            except Exception as exc:
                job.update(status="failed", preparing=False, error=str(exc) or "研究任务失败。")
                record(path, stage, "failed", text=job["error"])
            finally:
                save_json(path/"stage.json", job)

    worker = Thread(target=run, name=f"{phase}-{path.name}", daemon=True)
    try:
        worker.start()
    except Exception:
        locks.close()
        raise
    return path.name


def replay(study, identity, values, lock):
    """Issue new sessions, with the original seed or the selected round's exact rows."""
    from . import campaign
    parent = campaign.folder(study, identity)
    if (campaign.status(parent) not in {"completed", "failed", "interrupted", "cancelled"}
            or not (parent/"result.json").exists()):
        raise ModelError("请等待实验执行结束再重跑。")
    data = read_json(parent/"program.json")
    if (values.get("digest") != fingerprint(parent/"program.json")
            or data["agenda_sha256"] != fingerprint(parent/"agenda.json")
            or read_json(parent/"result.json")["program_sha256"] != values["digest"]):
        raise ModelError("设计或计划已变化。")
    batch = next((b for b in data["batches"] if b["id"] == values.get("batch")), None)
    if not batch:
        raise ModelError("请选择有效的实验批次。")
    number = values.get("round")
    if number is not None:
        item = campaign.view(study, identity)
        rows = next((r["tasks"] for b in item["batches"] if b["id"] == batch["id"]
                     for r in b["rounds"] if type(number) is int and r["number"] == number), None)
        if not rows:
            raise ModelError("请选择有方案记录的轮次。")
        frozen = [list(t["options"]) for t in rows]
        batch.update(replay=frozen, preview=frozen, rounds_limit=1, budget=len(frozen))
    # An explicit replay asks for fresh evidence, including any control in its rows.
    batch.pop("control_ref", None)
    batch["session"] = uuid4().hex
    batch["original_index"] = batch["seed"] - data["limits"]["seed"]
    limits = data["limits"]
    limits.update(batches=1, workers=limits["workers"] // limits["parallel"], parallel=1)
    path = branch(study, parent, "replay", source_batch=batch["id"], source_round=number)
    save_json(path/"program.json", dict(batches=[batch], limits=limits, designer_usage=None,
                                         agenda_sha256=fingerprint(path/"agenda.json")))
    record(path, "executor", "replay", payload=dict(source=identity, batch=batch["id"], round=number))
    campaign.launch(study, path.name, lock, fingerprint(path/"program.json"))
    return path.name
