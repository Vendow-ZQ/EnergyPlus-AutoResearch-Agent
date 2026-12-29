"""Bind a prepared Web study to the SET research loop without changing its state."""
from pathlib import Path
from uuid import UUID, uuid4

from ...energyplus.building_scope import grouped
from ...energyplus.catalog import ModelError
from ...workspace import fingerprint, workspace_path
from .. import physics_matrix
from .contracts import Scope
from .executor import EnergyPlusExecutor
from .orchestrator import DesignPolicy, ExperimentOrchestrator


def native_orchestrator(study_id: str, ids: list[str], *, design: DesignPolicy, budget: int,
                        minutes: int = 10, workers: int = 1, cancel_file: Path | None = None,
                        session: UUID | None = None):
    """Only grant the named frozen glazing/roof levels. Never expand an axis product."""
    physics_matrix.check_stop(cancel_file)
    source, frozen, run, sql, idf, weather, solver, options = physics_matrix.native_context(study_id, ids)
    if (not ids or frozen["case"]["resilience_index"] != "SET" or frozen["case"].get("annual")
            or any(not grouped(options[i]) for i in ids)):
        raise ModelError("Requires whole-building options and an outage-only SET contract.")
    scope = Scope(study_id=study_id, contract_sha256=fingerprint(source / "contract.json"),
                  baseline_idf=fingerprint(idf), minutes=minutes)
    folder = workspace_path(f"workbench/autoresearch/{study_id}/{(session or uuid4()).hex}")
    artifacts = folder / "artifacts"
    artifacts.mkdir(parents=True)
    # An isolated cache namespace per arm. The solver needs only the scoring rule.
    scoring = {"score_method": frozen["score_method"]}
    compute = physics_matrix.prepare_solver(artifacts, artifacts, run, scoring, solver, weather, idf,
                                            minutes, False, cancel_file)
    executor = EnergyPlusExecutor(scope, {i: options[i] for i in ids}, compute, artifacts,
                                  lambda: physics_matrix.measure(sql.parent, run, scoring))
    return ExperimentOrchestrator(scope=scope, options={i: options[i]["type"] for i in ids},
                                  budget=budget, folder=folder / "ledger", design=design,
                                  executor=executor, workers=workers)
