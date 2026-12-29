"""Real planners, tools and ledgers with fake inference and physics boundaries."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from agent import workspace
from agent.energyplus.catalog import ModelError, read_json
from agent.llm.stream import ModelTurn, ToolRequest
from agent.research.autoresearch import campaign, planning
from agent.research.autoresearch.contracts import Observation, RunReceipt, Scope
from agent.research.autoresearch.design import BatchSpec, DesignTool, Limits, Program
from agent.research.autoresearch.orchestrator import DesignState, ExperimentOrchestrator
from agent.research.store import save_json, study_path
from agent.workspace import display_path, fingerprint, workspace_path

STUDY = "test"
A, B, C = "window_glazing", "roof_insulation", "wall_insulation"
REQUEST = dict(goal="SET resilience", grants=[A,B], profile="local", model="reference")
LIMITS = dict(batches=2, rounds=2, width=4, parallel=2, workers=4, minutes=10, seed=42)
SPEC = dict(hypothesis=1, purpose="Test interaction", factors=[A,B], levels=[], tool="ablation", expected="Positive")


class CampaignTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(workspace, "AGENT_ROOT", self.root))
        self.source = study_path(STUDY)
        self.source.mkdir(parents=True)
        save_json(self.source/"state.json", {"status":"ready"})
        self.candidates = [dict(id=f"{k}-{i}", type=k, target=dict(scope="whole_building", name=k),
                                parameter=dict(name="x", value=i, unit="m")) for k in (A,B,C) for i in range(5)]
        save_json(self.source/"contract.json", dict(candidates=self.candidates,score_method={}))
        self.env = dict(digest=fingerprint(self.source/"contract.json"), geometry=dict(idf_sha256="0"*64),
                        score=53, zones={"Z":{"peak_index_c":33}},
                        measures=[dict(type=k, labels=[k], enabled=True, option_ids=["x"], caution=None)
                                  for k in (A,B,C)])
        self.enterContext(patch.object(campaign, "baseline", return_value=self.env))
        self.enterContext(patch.object(campaign, "native_orchestrator", side_effect=self.bind))
        self.fail_run = None

    def bind(self, study, ids, **kwargs):
        root = workspace_path(f"workbench/autoresearch/{study}/{kwargs['session'].hex}")
        artifacts = root/"artifacts"
        artifacts.mkdir(parents=True)
        scope = Scope(study_id=study, contract_sha256=self.env["digest"], baseline_idf="0"*64, minutes=10)
        def execute(spec):
            if spec.run_id == self.fail_run:
                raise ModelError("bad solve")
            path = artifacts/f"{spec.run_id}.json"
            score = 55.0 + len(spec.options)
            save_json(path, dict(options=spec.options, scores={"SET":score}, metrics={"zones":{}}, audit={}))
            return RunReceipt(spec=spec, status="verified", artifact=display_path(path), set_score=score)
        return ExperimentOrchestrator(scope=scope, options={o["id"]:o["type"] for o in self.candidates if o["id"] in ids},
                                      folder=root/"ledger", executor=SimpleNamespace(execute=execute),
                                      workers=kwargs["workers"], budget=kwargs["budget"], design=kwargs["design"])

    def prepare(self, request=REQUEST, limits=LIMITS):
        identity = campaign.create(STUDY, request)
        campaign.design(STUDY, identity, limits)
        path = campaign.folder(STUDY, identity)
        save_json(path/"result.json", dict(program_sha256=fingerprint(path/"program.json"), status="queued"))
        return identity, path

    def test_end_to_end_parallel_batches_rounds_and_memory(self):
        identity, path = self.prepare()
        campaign.work(STUDY, identity)
        data = campaign.dashboard(STUDY)["current"]
        self.assertEqual(data["status"], "completed")
        self.assertEqual(len(data["batches"]), 2)
        for b in data["batches"]:
            self.assertEqual(len(b["rounds"]), 2)
            self.assertEqual([list(r["options"]) for r in b["rounds"][0]["tasks"]], b["preview"])
            self.assertEqual(b["rounds"][0]["interaction"], 0 if len(b["spec"]["factors"]) == 2 else None)
            rows = [r for rnd in b["rounds"] for r in rnd["tasks"]]
            self.assertEqual(len(set(r["options"] for r in rows)), len(rows))
            self.assertTrue(all(r["design"] and r["artifact"] for r in rows))
        prior = campaign.recall(STUDY, self.env["digest"], [A,B])
        self.assertEqual(prior[0]["campaign"], identity)
        self.assertEqual(set(prior[0]["tested"]), {A,B})
        self.assertEqual(campaign.recall(STUDY, self.env["digest"], [A]), [])
        self.assertEqual(campaign.recall(STUDY, "changed", [A,B]), [])
        self.assertEqual(read_json(self.source/"state.json"), {"status":"ready"})
        with self.assertRaises(ModelError):
            campaign.launch(STUDY, identity, None, fingerprint(path/"program.json"))

    def test_failure_stops_branch_and_does_not_feed_planner(self):
        self.fail_run = "r1-2"
        identity, _ = self.prepare()
        campaign.work(STUDY, identity)
        view = campaign.view(STUDY, identity)
        self.assertEqual(view["status"], "failed")
        self.assertTrue(all(len(b["rounds"]) == 1 for b in view["batches"]))
        self.assertIsNone(view["batches"][0]["rounds"][0]["interaction"])
        self.assertFalse(campaign.recall(STUDY, self.env["digest"], [A,B]))

    def test_model_calls_use_authorized_context_and_typed_tools(self):
        req = dict(REQUEST, profile="provider", model="example")
        self.enterContext(patch.object(planning, "list_chat_models", return_value=[SimpleNamespace(**req)]))
        model = self.enterContext(patch.object(planning, "open_model")).return_value.__enter__.return_value
        agenda, _ = planning.plan(planning.PlanRequest(**REQUEST), self.env, [])
        program = Program(batches=[BatchSpec(**SPEC), BatchSpec(**dict(SPEC,tool="lhs"))])
        def reply(name, data):
            return ModelTurn(text="", calls=[ToolRequest(name=name, arguments=data.model_dump_json())], continuation=[])
        model.stream.side_effect = [reply("save_research_agenda",agenda),reply("design_experiments",program)]
        _, path = self.prepare(req)
        self.assertEqual([r["spec"]["tool"] for r in read_json(path/"program.json")["batches"]],["ablation","lhs"])
        for call in model.stream.call_args_list:
            self.assertNotIn(C,call.args[0][1]["content"])
            self.assertEqual(len(call.kwargs["tools"]),1)
        bad = dict(REQUEST, grants=[A,A])
        with self.assertRaises(ModelError):
            campaign.create(STUDY, bad)
        model.stream.side_effect = [reply("save_research_agenda",agenda)]
        with self.assertRaises(ModelError):
            campaign.create(STUDY, dict(req, grants=[A]))

    def test_tampered_plan_cannot_launch(self):
        identity, path = self.prepare()
        save_json(path/"program.json",{})
        campaign.work(STUDY, identity)
        self.assertEqual(read_json(path/"result.json")["status"],"failed")
        campaign.native_orchestrator.assert_not_called()

    def test_tools_scope_reproducibility_and_feedback(self):
        options={r["id"]:dict(value=r["parameter"]["value"],factor=r["type"]) for r in self.candidates}
        q = SimpleNamespace(factors=[A,B,C])
        def make(spec, **limits):
            return DesignTool(BatchSpec(**dict(SPEC,**spec)),q,options,Limits(**dict(LIMITS,**limits)),42)
        for name in ("ablation","lhs","bayes","beam"):
            tool=make(dict(tool=name))
            rows=tool.preview()
            self.assertEqual(rows,tool.preview())
            self.assertEqual(rows[0],())
            self.assertEqual(len(set(rows)),4)
            def follow(values):
                state=DesignState(remaining=4, attempted=tuple(tuple(sorted(row)) for row in rows),
                                  observations=tuple(Observation(run_id=f"r{i}",options=r,set_score=v)
                                                     for i,(r,v) in enumerate(zip(rows,values))))
                return tool.select(state)
            a,b = follow([0.,90.,30.,50.]),follow([90.,0.,50.,30.])
            self.assertFalse(set(a)&set(rows))
            if name in ("bayes","beam"):
                self.assertNotEqual(a,b)
        with self.assertRaises(ModelError):
            make(dict(factors=[A,C]),minutes=1)
        with self.assertRaises(ModelError):
            make(dict(factors=[C]))
        with self.assertRaises(ModelError):
            make(dict(levels=[A+"-8",B+"-2"]))
        with self.assertRaises(ModelError):
            make({},width=2)
        with self.assertRaises(ModelError):
            make(dict(rounds=3))
        self.assertEqual(make(dict(rounds=1)).capacity,4)
        self.assertEqual(len(make(dict(factors=[C]),minutes=1).preview()),2)

    def test_interaction_requires_matched_settled_controls(self):
        def round_data(key, *rows):
            return dict(settled=True, tasks=[dict(id=f"{key}-{i}", options=options, status="verified", set_score=score)
                                            for i, (options, score) in enumerate(rows)])
        rounds=[round_data("r1", ([],60), (["a","b"],67), (["a"],62), (["b2"],66))]
        self.assertEqual(campaign.contrasts(rounds)[0]["missing"], [("b",)])
        rounds.append(round_data("r2",(["b"],63)))
        self.assertEqual(campaign.contrasts(rounds)[0]["interaction"], 2)
        rounds[1]["settled"]=False
        self.assertNotIn("interaction",campaign.contrasts(rounds)[0])
