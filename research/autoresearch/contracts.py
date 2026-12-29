"""Immutable SET-only records exchanged between the three research layers."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

from ..contracts import Identifier

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Design = tuple[Identifier, ...]  # empty means the unmodified control


class Record(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", allow_inf_nan=False)


class Scope(Record):
    study_id: Identifier
    contract_sha256: Digest
    baseline_idf: Digest
    minutes: Literal[1, 10]
    metric: Literal["SET"] = "SET"


class ResearchIntent(Record):
    hypothesis: Text
    evidence_required: Text
    limitations: Text
    next_step: Text
    factors: tuple[Identifier, ...] = Field(min_length=1)
    max_runs: PositiveInt
    evidence_refs: tuple[Identifier, ...] = ()


class Stop(Record):
    reason: Text


class RunSpec(Record):
    scope: Scope
    run_id: Identifier
    options: Design


class RunReceipt(Record):
    spec: RunSpec
    status: Literal["verified", "failed", "cancelled"]
    set_score: float | None = Field(default=None, ge=0, le=100)
    artifact: Text | None = None
    error: Text | None = None

    @model_validator(mode="after")
    def check_outcome(self):
        if self.status == "verified":
            if self.set_score is None or not self.artifact or self.error:
                raise ValueError("Verified SET observations require a score and evidence.")
        elif self.set_score is not None or not self.error:
            raise ValueError("Unverified runs require a reason and cannot carry a score.")
        return self


class Observation(Record):
    run_id: Identifier
    options: Design
    set_score: float


class RoundEvidence(Record):
    intent: ResearchIntent
    spent: int
    remaining: int
    observations: tuple[Observation, ...]
    unverified: tuple[Identifier, ...]
    rejection: Text | None = None


class PlannerContext(Record):
    goal: Text
    scope: Scope
    factors: tuple[Identifier, ...]
    remaining: int
    history: tuple[RoundEvidence, ...] = ()


class ResearchResult(Record):
    stop: Stop
    context: PlannerContext
