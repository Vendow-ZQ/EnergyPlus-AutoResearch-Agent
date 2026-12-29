"""Build and verify candidates from persisted retrofit proposals."""

import json
import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .candidates import copy_model_tree
from .catalog import ModelError, ModelRevision, get_model, local_path, read_json
from .inspection import field_key, input_path, read_input
from .retrofit_plans import record_retrofit_plan
from .measures import prepare_operations
from .simulation import finish_run
from ..workspace import atomic_text, candidate_path, display_path, fingerprint, read_text, tree_digest
from ..file_editing import prepare_replacements


def checked_field(path: Path, check: dict) -> dict:
    try:
        expected = json.loads(check["expected_json"])
    except ValueError as error:
        raise ModelError("expected_json must be a valid JSON field value.") from error
    fields = [field["value"] for obj in read_input(path)["objects"] if obj["id"] == check["object_id"]
              for field in obj["fields"] if field_key(field["field"]) == field_key(check["field"])]
    if len(fields) != 1 or fields[0] != expected or isinstance(fields[0], bool) != isinstance(expected, bool):
        raise ModelError(f"Read-back mismatch for {check['object_id']} / {check['field']} in {check['view']}.")
    return {key: check[key] for key in ("view", "object_id", "field")} | {"value": fields[0]}


def translate_for_verification(folder: Path, source: Path, record: dict, cancel_file: Path | None) -> Path:
    copy_model_tree(source, folder / "inputs")
    result = finish_run(folder, record, {"action": "translate"}, 360,
                        **({"cancel_file": cancel_file} if cancel_file is not None else {}))
    if result["status"] != "translated":
        log = folder / "launcher.log"
        detail = log.read_text(errors="replace")[-600:].strip() if log.is_file() else ""
        raise ModelError(f"Candidate translation failed: {result.get('error', result['status'])} {detail}".strip())
    return folder / "simulation/in.idf"


def build_experiment_model(values: dict, *, baseline_model: ModelRevision | None = None,
                           cancel_file: Path | None = None, frozen_option: dict | None = None,
                           expected_baseline: str | None = None) -> dict:
    keys = ("model_id", "revision", "plan_id")
    identity = {key: values[key] for key in keys}
    plan = record_retrofit_plan({**identity, "action": "get"})["record"]
    selected = sorted(set(values["measure_numbers"]))
    if not selected or selected[0] < 1 or selected[-1] > len(plan["plan"]["measures"]):
        raise ModelError("One or more measure numbers do not exist in the saved plan.")
    glazing, edit = values.get("glazing", []), values.get("source_edit")
    baseline = baseline_model if baseline_model is not None else get_model(values["model_id"], values["revision"])
    for evidence in plan["inputs"].values():
        if fingerprint(local_path(baseline.folder, evidence["file"])) != evidence["sha256"]:
            raise ModelError("The baseline changed since the plan was saved. Inspect the model and save a new plan.")
    baseline_sha = tree_digest(baseline.folder)
    if expected_baseline is not None and baseline_sha != expected_baseline:
        raise ModelError("Baseline changed since option discovery.")
    request = {**identity, "measure_numbers": selected, "glazing": glazing, "source_edit": edit, "baseline_sha256": baseline_sha}
    request.update({key: values[key] for key in ("roof_insulation", "measure") if values.get(key)})
    if not glazing and not edit and not (request.keys() & {"roof_insulation", "measure"}):
        raise ModelError("Provide a registered measure or an exact source edit with read-back checks.")
    if "measure" in request and plan["plan"].get("candidate") != request["measure"]:
        raise ModelError("The structured measure differs from the saved plan.")
    request_sha = sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    candidate_id = values.get("candidate_id", f"exp-{request_sha[:16]}")
    destination = candidate_path(candidate_id)
    if destination.exists():
        return existing_candidate(destination, request_sha)

    operations = prepare_operations(values, baseline, frozen_option=frozen_option)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".experiment-model-", dir=destination.parent) as staging:
        folder = Path(staging)
        copy_model_tree(baseline.folder, folder / "baseline")
        if tree_digest(folder / "baseline") != baseline_sha:
            raise ModelError("The baseline changed while it was copied. Retry with a stable model.")
        copy_model_tree(folder / "baseline", folder / "model")
        entry = baseline.entry.relative_to(baseline.folder)
        candidate = ModelRevision(folder / "model", folder / "model" / entry, baseline.manifest)
        seed, stage = input_path(candidate, "source")
        record = {"version": 1, "candidate_id": candidate_id, "baseline": baseline.describe(), "entry": entry.as_posix(),
                  "plan": identity, "measure_numbers": selected, "baseline_sha256": baseline_sha,
                  "request_sha256": request_sha}
        is_workflow = entry.suffix.lower() == ".osw"
        if is_workflow:
            record["original_workflow"] = read_json(candidate.entry)
        baseline_seed = folder / "baseline" / seed.relative_to(candidate.folder)
        checks = edit["checks"] if edit else []
        if not is_workflow and stage != "native_input" and any(item["view"] == "solver" for item in checks):
            raise ModelError("Solver read-back for an OSM requires its registered OSW workflow.")
        if edit:
            if fingerprint(seed) != edit["expected_sha256"]:
                raise ModelError("The source hash differs from expected_sha256. Read the registered source again.")
            after, _ = prepare_replacements(read_text(seed), edit["edits"])
            atomic_text(seed, after)
            if operations:
                edited_seed = folder / seed.name
                shutil.copyfile(seed, edited_seed)
        receipts = {}
        for implementation, operation in operations:
            receipt = implementation.apply(seed, operation)
            comparison_seed = baseline_seed
            if edit:
                comparison_seed = edited_seed
            receipt["source"] = implementation.verify(comparison_seed, seed, operation, receipt)
            receipts[implementation.key] = receipt

        solver = seed
        if is_workflow:
            verifying = folder / "verification"
            solver = translate_for_verification(verifying, candidate.folder, record, cancel_file)
            if operations:
                with TemporaryDirectory(prefix=".control-idf-", dir=folder) as directory:
                    control_root = Path(directory)
                    control_source = folder / "baseline"
                    if edit:
                        control_source = control_root / "source"
                        copy_model_tree(folder / "baseline", control_source)
                        shutil.copyfile(edited_seed, control_source / seed.relative_to(candidate.folder))
                    control_idf = translate_for_verification(control_root / "translation", control_source, record, cancel_file)
                    for implementation, operation in operations:
                        receipt = receipts[implementation.key]
                        receipt["solver"] = implementation.verify(control_idf, solver, operation, receipt)
                        receipt["baseline_solver_sha256"] = fingerprint(control_idf)
        readback = [checked_field(seed if item["view"] == "source" else solver, item) for item in checks]
        model_sha = tree_digest(candidate.folder)
        if model_sha == baseline_sha:
            raise ModelError("The candidate does not contain any change from the baseline.")
        verification = {"status": "verified", "level": "translated_idf" if is_workflow else "source_readback",
                        "sha256": fingerprint(solver), "fields": readback, "glazing": []}
        if receipts:
            verification["measures"] = receipts
        for implementation, _ in operations:
            if implementation.legacy_key:
                receipt = receipts[implementation.key]
                verification[implementation.legacy_key] = (
                    implementation.legacy_receipt(receipt) if implementation.legacy_receipt else receipt
                )
        if edit and operations:
            edited_seed.unlink()
        if is_workflow:
            verification["solver_input"] = display_path(destination / solver.relative_to(folder))
            shutil.rmtree(verifying / "inputs")
            (verifying / "result.json").unlink()
        record.update(model_sha256=model_sha, verification=verification, operations={"glazing": glazing, "source_edit": edit})
        record["operations"].update({key: request[key] for key in ("roof_insulation", "measure") if key in request})
        atomic_text(folder / "candidate.json", json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        try:
            folder.rename(destination)
        except OSError:
            if destination.exists():
                return existing_candidate(destination, request_sha)
            raise
    return candidate_receipt(destination, record, "verified")


def existing_candidate(destination: Path, request_sha: str) -> dict:
    record = read_json(destination / "candidate.json")
    if record.get("request_sha256") != request_sha or tree_digest(destination / "model") != record.get("model_sha256"):
        raise ModelError("That candidate number already has different inputs. Use a new candidate_id.")
    return candidate_receipt(destination, record, "already_verified")


def candidate_receipt(destination: Path, record: dict, status: str) -> dict:
    return {"status": status, "candidate_id": record["candidate_id"], "baseline": record["baseline"],
            "plan": record["plan"], "measure_numbers": record["measure_numbers"], "verification": record["verification"],
            "candidate_record": display_path(destination / "candidate.json"),
            "entry": display_path(destination / "model" / record["entry"])}
