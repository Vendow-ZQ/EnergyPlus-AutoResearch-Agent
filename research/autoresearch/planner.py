"""L3: choose a research question or stop. No solver, queue or file access."""
from dataclasses import dataclass
from typing import Protocol

from .contracts import PlannerContext, ResearchIntent, Stop


class ResearchPlanner(Protocol):
    def decide(self, context: PlannerContext) -> ResearchIntent | Stop: ...


@dataclass(frozen=True)
class FixedPlanner:
    """Pre-registered control policy. A rejected round also consumes one decision."""
    intents: tuple[ResearchIntent, ...]

    def decide(self, context: PlannerContext) -> ResearchIntent | Stop:
        index = len(context.history)
        if index >= len(self.intents):
            return Stop(reason="plan_complete")
        return self.intents[index]
