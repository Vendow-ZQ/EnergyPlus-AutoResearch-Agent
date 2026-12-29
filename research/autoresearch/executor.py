"""L1: one immutable task in, one matching receipt out."""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ...energyplus.catalog import ModelError
from ...energyplus.simulation import RunCancelled
from ...workspace import display_path
from ..store import save_json
from .contracts import RunReceipt, RunSpec, Scope


class ExperimentExecutor(Protocol):
    def execute(self, spec: RunSpec) -> RunReceipt: ...


def execute_one(executor: ExperimentExecutor, spec: RunSpec) -> RunReceipt:
    """Isolate worker failures without attributing another task's output to this one."""
    try:
        receipt = executor.execute(spec)
        if not isinstance(receipt, RunReceipt) or receipt.spec != spec:
            raise ValueError("Mismatched experiment receipt")
        return receipt
    except RunCancelled:
        return RunReceipt(spec=spec, status="cancelled", error="Cancelled")
    except Exception as exc:
        return RunReceipt(spec=spec, status="failed", error=f"{type(exc).__name__}: {exc}")


@dataclass(frozen=True)
class EnergyPlusExecutor:
    scope: Scope
    options: dict[str, dict]
    compute: Callable
    folder: Path
    reference: Callable
    native_minutes: int = 1
    prepared_control: Callable | None = None

    def execute(self, spec: RunSpec) -> RunReceipt:
        if spec.scope != self.scope or any(i not in self.options for i in spec.options):
            raise ModelError("Task does not match the authorized study.")
        choices = [self.options[i] for i in spec.options]
        if len({o["type"] for o in choices}) != len(choices):
            raise ModelError("Choose one setting per factor.")
        shared = not choices and self.prepared_control is not None
        row = self.prepared_control() if shared else self.compute(choices)
        if (row["cache_hit"] is not shared or tuple(row["options"]) != spec.options
                or row["audit"]["interval_minutes"] != self.scope.minutes
                or row["inputs"]["in.idf"] != row["outputs"]["in.idf"]):
            raise ModelError("Unexpected result source, options, timestep or submitted IDF.")
        if shared:
            if (self.scope.minutes != self.native_minutes or row["inputs"]["in.idf"] != self.scope.baseline_idf
                    or not row.get("control_ref") or not row["outputs"].get("eplusout.sql") or row["solver_s"] != 0):
                raise ModelError("Invalid prepared control.")
        elif not choices and self.scope.minutes == self.native_minutes:
            if (row["inputs"]["in.idf"] != self.scope.baseline_idf
                    or any(row[k] != v for k, v in self.reference().items())):
                raise ModelError("Control does not reproduce the prepared baseline.")
        path = self.folder / f"{spec.run_id}.json"
        save_json(path, row)
        return RunReceipt(spec=spec, status="verified", set_score=row["scores"]["SET"], artifact=display_path(path))
