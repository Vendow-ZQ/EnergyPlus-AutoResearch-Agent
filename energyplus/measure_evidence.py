"""Read back the submitted solver input using the selected measure's verifier."""

from .inspection import input_path
from .measures import implementation
from .run_results import load_simulation_result
from ..workspace import candidate_path


def verify_submitted(baseline, item, candidate_id, verification, control_reference, run_reference):
    measure = implementation(item["type"])
    before = load_simulation_result(control_reference)
    after = load_simulation_result(run_reference)
    _, before_idf = before.artifact_paths()
    _, after_idf = after.artifact_paths()
    folder = candidate_path(candidate_id)
    relative = input_path(baseline, "source")[0].relative_to(baseline.folder)
    prepared = measure.prepare(baseline, item, legacy=False)
    receipt = verification["measures"][measure.key]
    return {"osm": measure.verify(folder / "baseline" / relative, folder / "model" / relative, prepared, receipt),
            "actual_idf": measure.verify(before_idf, after_idf, prepared, receipt)}
