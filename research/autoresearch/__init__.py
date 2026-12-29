"""Research loop for Python and fixed Web plans. Single trials and grids keep their own protocols."""
from ..store import save_json
from .contracts import PlannerContext, ResearchIntent, ResearchResult, RoundEvidence, RunReceipt, RunSpec, Scope, Stop
from .executor import ExperimentExecutor
from .orchestrator import DesignBatch, DesignPolicy, DesignState, ExperimentOrchestrator
from .planner import FixedPlanner, ResearchPlanner


def run_research(goal: str, planner: ResearchPlanner, orchestrator: ExperimentOrchestrator, *,
                 max_rounds: int, masked: bool = False) -> ResearchResult:
    """Only release the planner's view. Invalid proposals consume a decision, never a solve."""
    if type(max_rounds) is not int or max_rounds < 1 or type(masked) is not bool:
        raise ValueError("Invalid research limits.")
    folder = orchestrator.folder
    if orchestrator.round_number or (folder / "research.json").exists():
        raise ValueError("Start a new research session.")
    context = PlannerContext(goal=goal, scope=orchestrator.scope, factors=orchestrator.factors,
                             remaining=orchestrator.state.remaining)
    save_json(folder / "research.json", dict(goal=context.goal, masked=masked, max_rounds=max_rounds))
    stop = Stop(reason="round_limit")
    for index in range(1, max_rounds + 1):
        save_json(folder / f"context-{index}.json", context.model_dump())
        decision = planner.decide(context)
        if isinstance(decision, Stop):
            stop = decision
            break
        if not isinstance(decision, ResearchIntent):
            raise TypeError("Expected ResearchIntent or Stop.")
        if masked and decision.evidence_refs:
            raise ValueError("Masked planners cannot reference hidden results.")
        evidence = orchestrator.conduct(decision)
        if masked:
            evidence = RoundEvidence(intent=decision, spent=evidence.spent, remaining=evidence.remaining,
                                     observations=(), unverified=(), rejection="Rejected" if evidence.rejection else None)
        context = context.model_copy(update={"remaining": evidence.remaining, "history": (*context.history, evidence)})
        if orchestrator.cancelled or not evidence.remaining:
            stop = Stop(reason="cancelled" if orchestrator.cancelled else "budget_exhausted")
            break
    save_json(folder / "stop.json", stop.model_dump())
    return ResearchResult(stop=stop, context=context)
