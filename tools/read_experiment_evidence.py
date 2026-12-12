"""Read the artifacts and observations from an existing experiment."""

from ..energyplus.catalog import ModelError
from ..energyplus.run_results import load_simulation_result
from ..metrics.energyplus_sql import available_outputs
from ..metrics.experiment_results import stored_metrics
from ..metrics.retrofit_evaluation import stored_evaluation
from . import nonempty
from .simulation_parameters import RUN_REFERENCE_PROPERTIES


READ_EXPERIMENT_EVIDENCE_TOOL = {
    "name": "read_experiment_evidence",
    "description": "Read a submitted or completed run, its SQL output catalog, saved metrics, or saved evaluation. "
                   "Use the run before computing metrics and cite retrieved evidence when planning the next round.",
    "parameters": {"type": "object", "properties": {
        **RUN_REFERENCE_PROPERTIES,
        "source": {"type": "string", "enum": ["openstudio", "scenario", "paired", "evaluation"]},
        "view": {"type": "string", "enum": ["run", "outputs", "metrics", "evaluation"]},
        "evaluation_id": nonempty("The saved evaluation ID for view=evaluation."),
        "output_contains": nonempty("Filter output names and keys for view=outputs."),
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
    }, "required": ["candidate_id", "run_id", "view"], "additionalProperties": False},
}


def read_experiment_evidence(values: dict) -> dict:
    view = values["view"]
    if view == "evaluation" and "evaluation_id" not in values:
        raise ModelError("Provide the saved evaluation_id.")
    if {"output_contains", "offset", "limit"} & values.keys() and view != "outputs":
        raise ModelError("Output filters are for view=outputs.")
    run = load_simulation_result(values, job_only=view == "run")
    if view == "run":
        return {"run": run.reference, "status": run.job_status, "scenario": run.scenario,
                "case_status": run.state["status"], "result": run.state}
    if view == "outputs":
        sql, _ = run.artifact_paths()
        return {"run": run.reference, **available_outputs(sql, values)}
    if view == "metrics":
        record, path = stored_metrics(run, values.get("metrics_id", "metrics"))
        return {"record": record, "metrics_record": path}
    record, path = stored_evaluation(run, values["evaluation_id"])
    return {"record": record, "evaluation_record": path}
