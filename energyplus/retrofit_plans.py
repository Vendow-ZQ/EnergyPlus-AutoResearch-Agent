"""Persist proposals and references to the model inputs they cite."""

import json
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path

from ..workspace import atomic_text, display_path, tree_digest, workspace_path
from .catalog import ModelError, ModelRevision, get_model, read_json, valid_id
from .inspection import input_path, provenance, read_input
from .run_results import read_evidence_record


def evidence_inputs(model: ModelRevision, plan: dict) -> dict:
    inputs = {}
    object_ids: dict[str, set[str]] = {}
    for measure in plan["measures"]:
        for evidence in measure["evidence"]:
            view = evidence["view"]
            if view not in inputs:
                path, stage = input_path(model, view)
                data = read_input(path)
                with path.open("rb") as stream:
                    digest = file_digest(stream, "sha256").hexdigest()
                inputs[view] = {**provenance(model, path, stage, data), "sha256": digest}
                object_ids[view] = {obj["id"] for obj in data["objects"]}
            if "object_id" in evidence and evidence["object_id"] not in object_ids[view]:
                raise ModelError(f"Evidence object {evidence['object_id']!r} was not found in the {view} input.")
    return inputs


def plan_directory(model_id: str, revision: str) -> Path:
    if not valid_id(model_id) or not valid_id(revision):
        raise ModelError("Use model_id and revision from list_models.")
    return workspace_path(f"workbench/_retrofit_plans/{model_id}/{revision}")


def find_saved_plan(model_id: str, revision: str, plan_id: str) -> dict | None:
    if not valid_id(plan_id):
        raise ModelError("Provide a valid plan_id.")
    path = workspace_path(display_path(plan_directory(model_id, revision) / f"{plan_id}.json"))
    return read_json(path) if path.is_file() else None


def cited_experiment_evidence(model: ModelRevision, plan: dict) -> dict:
    references = plan.get("experiment_evidence", {})
    baseline_path = references.get("baseline_metrics")
    prior = references.get("previous_evaluation")
    if prior:
        evaluation = read_evidence_record(prior, "evaluations")
        prior_baseline = evaluation.get("baseline_metrics")
        if not isinstance(prior_baseline, str) or (baseline_path and baseline_path != prior_baseline):
            raise ModelError("The previous evaluation must cite the same baseline metrics.")
        baseline_path = prior_baseline
    if baseline_path:
        baseline = read_evidence_record(baseline_path, "metrics")
        identity = baseline.get("baseline") or {}
        if baseline.get("case") != "baseline" or (identity.get("model_id"), identity.get("revision")) != (
            model.folder.parent.name, model.folder.name,
        ):
            raise ModelError("The cited metrics must belong to the registered baseline revision.")
        if baseline.get("baseline_sha256") and baseline["baseline_sha256"] != tree_digest(model.folder):
            raise ModelError("The cited baseline metrics describe different model inputs.")
    return {key: path for key, path in (("baseline_metrics", baseline_path), ("previous_evaluation", prior)) if path}


def record_retrofit_plan(values: dict, *, baseline_model: ModelRevision | None = None) -> dict:
    action, model_id, revision = (values[key] for key in ("action", "model_id", "revision"))
    root = plan_directory(model_id, revision)
    if action == "list":
        if "plan" in values or "plan_id" in values:
            raise ModelError("Omit plan and plan_id when listing retrofit plans.")
        plans = sorted(path.stem for path in root.glob("*.json") if valid_id(path.stem) and path.is_file()
                       and not path.is_symlink())
        offset, limit = values.get("offset", 0), values.get("limit", 10)
        end = offset + limit
        return {"model_id": model_id, "revision": revision, "plan_ids": plans[offset:end],
                "next_offset": end if end < len(plans) else None}

    plan_id = values.get("plan_id")
    if not valid_id(plan_id):
        raise ModelError("Provide a plan_id with letters, numbers, dots, underscores or hyphens.")
    if "offset" in values or "limit" in values:
        raise ModelError("Use offset and limit only when listing retrofit plans.")
    path = workspace_path(display_path(root / f"{plan_id}.json"))
    if action == "get":
        if "plan" in values:
            raise ModelError("Omit plan when reading a saved retrofit plan.")
        if not path.is_file():
            raise ModelError("Retrofit plan not found. Use action=list to find saved plan IDs.")
        return {"record": read_json(path), "record_path": display_path(path)}

    if "plan" not in values:
        raise ModelError("Provide the proposed measures and evidence in plan when saving.")
    plan = values["plan"]
    status = "already_saved"
    if not path.is_file():
        model = baseline_model if baseline_model is not None else get_model(model_id, revision)
        record = {"version": 1, "plan_id": plan_id, "model": model.describe(),
                  "created_at": datetime.now(UTC).isoformat(), "validation_status": "untested",
                  "inputs": evidence_inputs(model, plan), "plan": plan}
        if evidence := cited_experiment_evidence(model, plan):
            record["experiment_evidence"] = evidence
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            atomic_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n", overwrite=False)
        except FileExistsError:
            pass
        else:
            status = "saved"
    if status == "already_saved" and read_json(path).get("plan") != plan:
        raise ModelError("This plan_id has different contents. Use a new plan_id to preserve the earlier proposal.")
    return {"status": status, "model_id": model_id, "revision": revision, "plan_id": plan_id,
            "validation_status": "untested", "record_path": display_path(path)}
