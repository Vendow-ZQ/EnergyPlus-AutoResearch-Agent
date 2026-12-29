"""L2: select exact designs, reserve a whole round, release results at the barrier."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from pydantic import Field

from ..store import save_json
from .contracts import Design, Digest, Identifier, Observation, Record, ResearchIntent, RoundEvidence, RunSpec, Scope
from .executor import ExperimentExecutor, execute_one


class DesignBatch(Record):
    method: Identifier
    seed: int | None = None
    study_id: Identifier | None = None
    contract_sha256: Digest | None = None
    rows: tuple[Design, ...] = Field(min_length=1)

    @classmethod
    def from_doe(cls, proposal: dict):
        """Import only the proposed rows. Separate controls must be arranged explicitly."""
        if any(row["route"] not in {"control", "single", "native_pair"} for row in proposal["designs"]):
            raise ValueError("A proposed combination requires review.")
        return cls(method=proposal["method"], seed=proposal["seed"], study_id=proposal.get("study_id"),
                   contract_sha256=proposal.get("contract_sha256"),
                   rows=tuple(tuple(row["ids"]) for row in proposal["designs"]))


class DesignState(Record):
    remaining: int
    attempted: tuple[Design, ...] = ()
    observations: tuple[Observation, ...] = ()


class DesignPolicy(Protocol):
    def __call__(self, intent: ResearchIntent, state: DesignState) -> DesignBatch: ...


class ExperimentOrchestrator:
    """One instance per study arm. Only this coordinator writes the round ledger."""

    def __init__(self, *, scope: Scope, options: dict[str, str], budget: int, folder: Path,
                 design: DesignPolicy, executor: ExperimentExecutor, workers: int = 1):
        if type(budget) is not int or budget < 1 or type(workers) is not int or not 1 <= workers <= 8:
            raise ValueError("Require a positive budget and 1–8 workers.")
        self.scope = scope
        self.options = MappingProxyType(dict(options))  # frozen candidate ID -> factor
        self.factors = tuple(sorted(set(options.values())))
        self.state = DesignState(remaining=budget)
        self.design = design
        self.executor = executor
        self.workers = workers
        self.folder = folder
        self.round_number = 0
        self.cancelled = False
        self.before_run = lambda: None
        self.report = lambda *args, **kwargs: None
        folder.mkdir(parents=True, exist_ok=False)
        save_json(folder / "protocol.json", dict(version=1, scope=scope.model_dump(), options=dict(self.options),
                                                 budget=budget, workers=workers))

    def _validate(self, intent: ResearchIntent, batch: DesignBatch) -> None:
        if ((batch.study_id is not None or batch.contract_sha256 is not None) and
                (batch.study_id, batch.contract_sha256) != (self.scope.study_id, self.scope.contract_sha256)):
            raise ValueError("DOE proposal does not match the frozen study.")
        if len(batch.rows) > intent.max_runs:
            raise ValueError("Design exceeds the intent budget.")
        seen = set(self.state.attempted)
        for row in batch.rows:
            if any(i not in self.options for i in row):
                raise ValueError("Unknown frozen option.")
            kinds = {self.options[i] for i in row}
            if len(kinds) != len(row) or not kinds.issubset(intent.factors):
                raise ValueError("Conflicting or out-of-scope factors.")
            key = tuple(sorted(row))
            if key in seen:
                raise ValueError("Duplicate design.")
            seen.add(key)

    def conduct(self, intent: ResearchIntent) -> RoundEvidence:
        if self.cancelled or not self.state.remaining:
            raise RuntimeError("Research already stopped.")
        self.round_number += 1
        directory = self.folder / f"round-{self.round_number}"
        directory.mkdir()
        save_json(directory / "intent.json", intent.model_dump())
        try:
            if intent.max_runs > self.state.remaining:
                raise ValueError("Requested budget exceeds remaining slots.")
            if len(set(intent.factors)) != len(intent.factors) or not set(intent.factors) <= set(self.factors):
                raise ValueError("Invalid research factors.")
            if not set(intent.evidence_refs) <= {o.run_id for o in self.state.observations}:
                raise ValueError("Unknown evidence reference.")
            batch = self.design(intent, self.state)
            self._validate(intent, batch)
        except ValueError as exc:
            evidence = RoundEvidence(intent=intent, remaining=self.state.remaining, spent=0,
                                     observations=(), unverified=(), rejection=str(exc) or "Invalid design")
        else:
            evidence = self._dispatch(directory, intent, batch)
        save_json(directory / "evidence.json", evidence.model_dump())
        return evidence

    def _dispatch(self, directory: Path, intent: ResearchIntent, batch: DesignBatch) -> RoundEvidence:
        specs = tuple(RunSpec(scope=self.scope, run_id=f"r{self.round_number}-{i}", options=row)
                      for i, row in enumerate(batch.rows, 1))
        remaining = self.state.remaining - len(specs)
        save_json(directory / "plan.json", dict(method=batch.method, seed=batch.seed, remaining=remaining,
                                                tasks=[spec.model_dump() for spec in specs]))
        self.state = DesignState(remaining=remaining, observations=self.state.observations,
                                 attempted=self.state.attempted + tuple(tuple(sorted(r)) for r in batch.rows))

        # Persist individual receipts when ready. Release the complete round in design order.
        def run(spec):
            self.before_run()
            save_json(directory / f"{spec.run_id}.start.json", dict(started=datetime.now(UTC).isoformat()))
            self.report("simulate", kind="tool", round=self.round_number, run=spec.run_id,
                        payload={"options": spec.options})
            return execute_one(self.executor, spec)

        with ThreadPoolExecutor(max_workers=min(self.workers, len(specs))) as pool:
            futures = [pool.submit(run, spec) for spec in specs]
            for future in as_completed(futures):
                receipt = future.result()
                save_json(directory / f"{receipt.spec.run_id}.json", receipt.model_dump())
                self.report(receipt.status, kind="observe", round=self.round_number, run=receipt.spec.run_id,
                            payload=receipt.model_dump())
            receipts = [future.result() for future in futures]
        self.cancelled = any(r.status == "cancelled" for r in receipts)
        observations = tuple(Observation(run_id=r.spec.run_id, options=r.spec.options, set_score=r.set_score)
                             for r in receipts if r.status == "verified")
        self.state = DesignState(remaining=remaining, attempted=self.state.attempted,
                                 observations=self.state.observations + observations)
        return RoundEvidence(intent=intent, spent=len(specs), remaining=remaining, observations=observations,
                             unverified=tuple(r.spec.run_id for r in receipts if r.status != "verified"))
