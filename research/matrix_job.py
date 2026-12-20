"""A durable, cancellable factorial search attached to a finished outage study."""
from pathlib import Path
from sys import argv
from uuid import uuid4

from .. import workspace
from ..energyplus.openstudio import resolve_openstudio
from ..energyplus.catalog import ModelError, read_json, valid_id
from ..energyplus.run_state import read_run_status
from ..energyplus.simulation import RunCancelled, launch_worker, wait_for_worker
from ..workspace import candidate_lock, display_path, workspace_path
from .store import require_visible_study, save_json, study_path


def job_folder(study_id, job_id):
    if not valid_id(study_id) or not valid_id(job_id):
        raise ModelError("Invalid study or job identifier.")
    return workspace_path(f"workbench/physics/{study_id}/jobs/{job_id}")


def current_job(study_id):
    ref = study_path(study_id) / "matrix.json"
    if not ref.exists():
        return None
    job = job_folder(study_id, read_json(ref)["job_id"])
    result = read_run_status(job)
    if result["status"] in ("queued", "running") and (job / "stop").exists():
        result["status"] = "stopping"
    return result


def stop(study_id, job_id):
    current = current_job(study_id)
    if not current or current["job_id"] != job_id or current["status"] not in ("running", "queued"):
        raise ModelError("组合任务已结束或已切换。")
    (job_folder(study_id, job_id) / "stop").touch()


def submit(study_id, payload):
    folder = study_path(study_id)
    require_visible_study(folder)
    with candidate_lock(folder, blocking=False) as lock:
        state = read_json(folder / "state.json")
        contract = read_json(folder / "contract.json")
        case = contract["case"]
        if (state["status"] != "completed" or state.get("baseline_status") != "ready"
                or not case.get("zones") or case.get("annual") or case.get("feedback") == "masked"):
            raise ModelError("组合复核仅适用于已完成的完整反馈断电批次。")
        previous = current_job(study_id)
        if set(payload) == {"resume"}:
            if (not previous or previous["job_id"] != payload["resume"]
                    or previous["status"] not in ("failed", "cancelled", "interrupted")):
                raise ModelError("请选择可恢复的任务。")
            ids = previous["ids"]
        elif set(payload) == {"ids"}:
            ids = payload["ids"]
        else:
            raise ModelError("请选择组合参数。")
        allowed = {c["id"]: c["type"] for c in contract["candidates"]}
        if (not isinstance(ids, list) or not all(valid_id(i) for i in ids) or len(set(ids)) != len(ids)
                or {allowed.get(i) for i in ids} != {"window_glazing", "roof_insulation"}):
            raise ModelError("仅接受冻结清单中互不重复的玻璃与屋面参数，至少各一项。")
        identity = uuid4().hex
        job = job_folder(study_id, identity)
        job.mkdir(parents=True)
        result = dict(job_id=identity, ids=ids, criterion=case["resilience_index"], resumed_from=payload.get("resume"))
        worker = launch_worker(job, result, "agent.research.matrix_job", [study_id, identity], resolve_openstudio(),
                               extra_fds=(lock.fileno(),))
        save_json(folder / "matrix.json", {"job_id": identity})
        wait_for_worker(worker, 0, job)
        return identity


def work(study_id, job_id):
    job = job_folder(study_id, job_id)
    state = job / "result.json"
    result = read_json(state)

    def update(**fields):
        result.update(fields)
        save_json(state, result)

    def screened(path, pair):
        update(phase="confirming", screen=display_path(path), pair=pair)

    try:
        update(status="running", phase="screening")
        from .physics_matrix import search
        evidence = search(study_id, result["ids"], result["criterion"], reuse=True,
                          cancel_file=job/"stop", progress=screened)
        update(status="completed", phase="finished", full=evidence["full"])
    except RunCancelled:
        update(status="cancelled")
    except Exception as exc:
        update(status="failed", error=str(exc) or type(exc).__name__)
        raise


if __name__ == "__main__":
    workspace.AGENT_ROOT = Path(argv[1]).resolve()
    work(*argv[2:])
