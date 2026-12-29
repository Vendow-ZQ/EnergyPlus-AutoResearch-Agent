"""Offline acceptance of the three-layer loop. Never starts a solver or calls a model."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from agent import workspace
from agent.energyplus.simulation import RunCancelled
from agent.research import doe, physics_matrix
from agent.research.autoresearch import (
    DesignBatch, ExperimentOrchestrator, FixedPlanner, ResearchIntent, ResearchResult,
    RunReceipt, Scope, Stop, run_research,
)
from agent.research.autoresearch.executor import EnergyPlusExecutor, execute_one
from agent.research.autoresearch.native import native_orchestrator
from agent.research.autoresearch.contracts import RunSpec

GLASS, ROOF = doe.NATIVE
OPTIONS = {"a1": GLASS, "a2": GLASS, "b1": ROOF, "b2": ROOF}
SCOPE = Scope(study_id="sample", contract_sha256="f"*64, baseline_idf="a"*64, minutes=10)
PAIR = (("a1", "b2"), ("a2", "b1"))


def question(limit=2, **kwargs):
    return ResearchIntent(hypothesis="Window and roof effects interact.", evidence_required="Matched cells",
                          limitations="One event", next_step="Check the control", factors=doe.NATIVE,
                          max_runs=limit, **kwargs)


def verified(spec, score=60.0):
    return RunReceipt(spec=spec, status="verified", set_score=score, artifact="private/row.json")


class ResearchLoopTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.executor = Mock()
        self.executor.execute.side_effect = verified

    def coordinator(self, rows=PAIR, *, budget=4, workers=1, policy=None, arm="trial"):
        return ExperimentOrchestrator(scope=SCOPE, options=OPTIONS, budget=budget, folder=self.root/arm,
                                      design=policy or (lambda i, s: DesignBatch(method="fixed", rows=rows)),
                                      executor=self.executor, workers=workers)

    def test_exact_parallel_rows_and_feedback_barrier(self):
        done = Event()
        completed = []

        def execute(spec):
            self.assertTrue((self.root/"trial/round-1/plan.json").exists())
            self.assertFalse(hasattr(spec, "hypothesis"))
            if spec.run_id == "r1-1":
                self.assertTrue(done.wait(3))
            completed.append(spec.options)
            done.set()
            return verified(spec)

        self.executor.execute.side_effect = execute
        coordinator = self.coordinator(workers=2)
        planner = Mock()
        planner.decide.side_effect = [question(), Stop(reason="enough")]
        result = run_research("SET", planner, coordinator, max_rounds=3)
        self.assertEqual(completed, list(reversed(PAIR)))
        self.assertEqual(result.stop.reason, "enough")
        context = planner.decide.call_args.args[0]
        self.assertEqual([o.options for o in context.history[0].observations], list(PAIR))
        self.assertEqual(context.remaining, 2)
        self.assertNotIn("private", context.model_dump_json())
        self.assertEqual(ResearchResult.model_validate_json(result.model_dump_json()), result)
        self.assertEqual(result.context, context)
        self.executor.execute.side_effect = verified
        self.assertEqual(self.coordinator(arm="serial").conduct(question()), context.history[0])

    def test_reject_entire_invalid_batch_before_launch(self):
        for idx, (rows, intent) in enumerate([
                (PAIR, question(1)), (PAIR, question(5)), (((), ("unknown",)), question()),
                ((("a1", "b2"), ("b2", "a1")), question()), ((("b1", "b2"),), question()),
                (((), ()), question()), (PAIR, question(evidence_refs=("missing",)))]):
            with self.subTest(rows=rows, intent=intent):
                o = self.coordinator(rows, arm=str(idx))
                result = run_research("SET", FixedPlanner((intent,)), o, max_rounds=1)
                self.assertTrue(result.context.history[0].rejection)
                self.assertEqual(result.context.remaining, 4)
                self.assertEqual(result.stop.reason, "round_limit")
        self.executor.execute.assert_not_called()

    def test_failure_is_not_zero_and_no_duplicate_in_next_round(self):
        def execute(spec):
            if spec.options == PAIR[0]:
                raise RuntimeError("private failure")
            return verified(spec, 0.0)

        self.executor.execute.side_effect = execute
        o = self.coordinator()
        result = run_research("SET", FixedPlanner((question(), question())), o, max_rounds=3)
        first, second = result.context.history
        self.assertEqual(first.unverified, ("r1-1",))
        self.assertEqual([v.set_score for v in first.observations], [0.0])
        self.assertEqual(second.spent, 0)
        self.assertIn("Duplicate", second.rejection)
        self.assertEqual(o.state.remaining, 2)
        self.assertEqual(result.stop.reason, "plan_complete")
        self.assertNotIn("private", result.model_dump_json())
        self.assertIn("private failure", (o.folder/"round-1/r1-1.json").read_text())

    def test_mask_hides_scores_and_choices_only_from_planner(self):
        def choose(intent, state):
            rows = (("a1",),) if not state.attempted else (("b1",),)
            if state.attempted:
                self.assertEqual(state.observations[0].set_score, 60)
            return DesignBatch(method="adaptive", rows=rows)

        o = self.coordinator(policy=choose, budget=2)
        result = run_research("SET", FixedPlanner((question(1), question(1))), o, max_rounds=3, masked=True)
        self.assertEqual(result.stop.reason, "budget_exhausted")
        self.assertEqual(len(o.state.observations), 2)
        self.assertFalse(any(e.observations for e in result.context.history))
        text = (o.folder/"context-2.json").read_text()
        self.assertNotIn("a1", text)
        self.assertNotIn("set_score", text)
        self.assertEqual(result.context.remaining, 0)

    def test_invalid_receipt_and_cancellation(self):
        def execute(spec):
            if spec.run_id == "r1-1":
                return verified(spec.model_copy(update={"run_id": "wrong"}))
            raise RunCancelled

        self.executor.execute.side_effect = execute
        o = self.coordinator()
        result = run_research("SET", FixedPlanner((question(), question())), o, max_rounds=2)
        self.assertEqual(result.stop.reason, "cancelled")
        self.assertEqual(result.context.history[0].unverified, ("r1-1", "r1-2"))
        self.assertFalse(o.state.observations)
        with self.assertRaises(ValueError):
            run_research("SET", FixedPlanner(()), o, max_rounds=1)

    def test_planner_can_redirect_a_second_round_using_verified_evidence(self):
        class AdaptivePlanner:
            def decide(self, context):
                if not context.history:
                    return question(1)
                observation, = context.history[-1].observations
                if observation.set_score < 70:
                    return question(1, evidence_refs=(observation.run_id,))
                return Stop(reason="sufficient")

        def design(intent, state):
            return DesignBatch(method="control" if not intent.evidence_refs else "pair",
                               rows=(PAIR[0],) if intent.evidence_refs else ((),))

        self.executor.execute.side_effect = lambda s: verified(s, 75 if s.options else 60)
        result = run_research("SET", AdaptivePlanner(), self.coordinator(policy=design), max_rounds=3)
        self.assertEqual(result.stop.reason, "sufficient")
        self.assertEqual(result.context.history[1].intent.evidence_refs, ("r1-1",))
        self.assertEqual(self.executor.execute.call_count, 2)

    def test_wrong_study_doe_never_reaches_executor(self):
        batch = DesignBatch(method="lhs", rows=PAIR, study_id="other", contract_sha256=SCOPE.contract_sha256)
        o = self.coordinator(policy=lambda i, s: batch)
        self.assertTrue(o.conduct(question()).rejection)
        self.executor.execute.assert_not_called()

    def test_l1_requires_fresh_physics_and_exact_minute_control(self):
        scope = SCOPE.model_copy(update={"minutes": 1})
        spec = RunSpec(scope=scope, run_id="control", options=())
        hashes = {"in.idf": scope.baseline_idf}
        row = dict(options=[], cache_hit=False, inputs=hashes, outputs=hashes,
                   audit=dict(interval_minutes=1), scores=dict(SET=65.0))
        compute = Mock()
        executor = EnergyPlusExecutor(scope, {}, compute, self.root, lambda: {"scores": row["scores"]})
        changed = {"in.idf": "b"*64}
        for update in (dict(cache_hit=True), dict(inputs=changed), dict(inputs=changed, outputs=changed),
                       dict(audit=dict(interval_minutes=10)), dict(scores=dict(SET=64.9))):
            compute.return_value = {**row, **update}
            receipt = execute_one(executor, spec)
            self.assertEqual(receipt.status, "failed")
            self.assertIsNone(receipt.set_score)
            self.assertFalse((self.root/"control.json").exists())
        with patch.object(workspace, "AGENT_ROOT", self.root):
            compute.return_value = row
            self.assertEqual(execute_one(executor, spec).status, "verified")

    def test_doe_and_native_adapter_without_solver(self):
        candidates = {key: dict(id=key, type=kind, target=dict(scope="whole_building", object_id=kind),
                                parameter=dict(name=kind, baseline=0, unit="m", value=int(key[1])))
                      for key, kind in OPTIONS.items()}
        proposal = doe.design(list(candidates.values()), doe.NATIVE, "lhs", 2, 7)
        batch = DesignBatch.from_doe(proposal)
        self.assertEqual(len(batch.rows), 2)
        proposal["designs"][0]["route"] = "review_required"
        with self.assertRaises(ValueError):
            DesignBatch.from_doe(proposal)
        frozen = dict(case=dict(resilience_index="SET"), score_method={})
        (self.root/"contract.json").write_text(json.dumps(frozen))
        idf = self.root/"input.idf"
        idf.write_text("test")
        native = (self.root, frozen, Mock(audit={"interval_minutes": 1}), None, idf, None, None, candidates)
        hashes = {"in.idf": "b"*64}
        solver = Mock(side_effect=lambda choices: dict(options=[o["id"] for o in choices], cache_hit=False,
                                                       inputs=hashes, outputs=hashes,
                                                       audit=dict(interval_minutes=10), scores=dict(SET=65.0)))
        with patch.object(workspace, "AGENT_ROOT", self.root), \
             patch.object(physics_matrix, "native_context", return_value=native), \
             patch.object(physics_matrix, "prepare_solver", return_value=solver):
            o = native_orchestrator("sample", list(OPTIONS), budget=2, design=lambda i, s: batch)
            result = run_research("SET", FixedPlanner((question(),)), o, max_rounds=1)
            self.assertEqual(solver.call_count, 2)
            self.assertEqual(tuple(v.options for v in result.context.history[0].observations), batch.rows)
            self.assertTrue((o.folder.parent/"artifacts/r1-1.json").is_file())
            frozen["case"]["resilience_index"] = "HI"
            with self.assertRaises(ValueError):
                native_orchestrator("sample", list(OPTIONS), budget=2, design=lambda i, s: batch)
