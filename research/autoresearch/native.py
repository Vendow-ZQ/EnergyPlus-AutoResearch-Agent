"""Bind a prepared Web study to the SET research loop without changing its state."""
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from ...energyplus.building_scope import grouped
from ...energyplus.catalog import ModelError
from ...metrics.retrofit_evaluation import evaluation_input
from ...workspace import display_path, fingerprint, workspace_path
from .. import physics_matrix
from .contracts import Scope
from .executor import EnergyPlusExecutor
from .orchestrator import DesignPolicy, ExperimentOrchestrator


def native_orchestrator(study_id: str, ids: list[str], *, design: DesignPolicy, budget: int,
                        minutes: int = 10, workers: int = 1, cancel_file: Path | None = None,
                        session: UUID | None = None, single_factor: bool = False, control_ref: dict | None = None):
    """Bind authorized native rows, or an explicitly scoped single OpenStudio factor."""
    physics_matrix.check_stop(cancel_file)
    source, frozen, run, sql, idf, weather, solver, options = physics_matrix.native_context(
        study_id, [] if single_factor else ids)
    if single_factor and (minutes != run.audit["interval_minutes"] or len(set(ids)) != len(ids) or not frozen.get("measure_schema")
                          or not set(ids) <= options.keys() or len({options[i]["type"] for i in ids}) != 1):
        raise ModelError("单项执行需要同一类冻结候选和基准原步长。")
    if (not ids or frozen["case"]["resilience_index"] != "SET" or frozen["case"].get("annual")
            or any(not grouped(options[i]) for i in ids)):
        raise ModelError("Requires whole-building options and an outage-only SET contract.")
    scope = Scope(study_id=study_id, contract_sha256=fingerprint(source / "contract.json"),
                  baseline_idf=fingerprint(idf), minutes=minutes)
    if control_ref is not None and (minutes != run.audit["interval_minutes"]
            or control_ref.get("candidate_id") != run.candidate_id or control_ref.get("run_id") != run.run_id):
        raise ModelError("共享原状与本次研究的基准不匹配。")
    folder = workspace_path(f"workbench/autoresearch/{study_id}/{(session or uuid4()).hex}")
    artifacts = folder / "artifacts"
    artifacts.mkdir(parents=True)
    # An isolated cache namespace per arm. The solver needs only the scoring rule.
    scoring = {"score_method": frozen["score_method"]}
    native = physics_matrix.prepare_solver(artifacts, artifacts, run, scoring, solver, weather, idf,
                                          minutes, False, cancel_file)
    def compute(choices):
        if single_factor and choices:
            from .single import single
            option, = choices
            return single(source, run, option, cancel_file)
        return native(choices)
    def shared_control():
        started = monotonic()
        physics_matrix.check_stop(cancel_file)
        results = physics_matrix.measure(sql.parent, run, scoring)
        record, _ = evaluation_input(run, control_ref)
        hashes = record["hashes"]
        inputs = {"in.idf": hashes["idf"], "epw": fingerprint(weather), "solver": fingerprint(solver)}
        if (results["metrics"] != record["metrics"] or results["audit"] != run.audit
                or inputs["epw"] != run.settings["weather_sha256"] or inputs["solver"] != run.settings["solver_sha256"]
                or fingerprint(source/"contract.json") != scope.contract_sha256):
            raise ModelError("共享原状与本次研究的基准不匹配。")
        outputs = {"in.idf": hashes["idf"], "eplusout.sql": hashes["sql"]}
        return dict(options=[], coverage={}, control_ref=control_ref, folder=display_path(sql.parent),
                    inputs=inputs, outputs=outputs, cache_hit=True, solver_s=0, elapsed_s=monotonic()-started,
                    **results)

    executor = EnergyPlusExecutor(scope, {i: options[i] for i in ids}, compute, artifacts,
                                  lambda: physics_matrix.measure(sql.parent, run, scoring),
                                  native_minutes=run.audit["interval_minutes"],
                                  prepared_control=shared_control if control_ref is not None else None)
    return ExperimentOrchestrator(scope=scope, options={i: options[i]["type"] for i in ids},
                                  budget=budget, folder=folder / "ledger", design=design,
                                  executor=executor, workers=workers)
