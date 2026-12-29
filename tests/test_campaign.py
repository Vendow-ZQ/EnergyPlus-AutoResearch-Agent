"""Real planners, tools and ledgers with fake inference and physics boundaries."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from agent import workspace
from agent.energyplus.catalog import ModelError, read_json
from agent.llm.stream import ModelTurn, ToolRequest
from agent.research.activity import activity_after
from agent.research.autoresearch import campaign, planning
from agent.research.autoresearch.contracts import Observation, RunReceipt, Scope
from agent.research.autoresearch.design import BatchSpec, DesignTool, Limits, Program
from agent.research.autoresearch.orchestrator import DesignState, ExperimentOrchestrator
from agent.research.outage_curve import campaign_curve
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
        events = [json.loads(row) for _, row in activity_after(path, 0)]
        self.assertEqual({e["stage"] for e in events}, {"planner", "orchestrator", "executor"})
        self.assertEqual(events[-1]["title"], "completed")
        self.assertFalse((self.source/"events.jsonl").exists())
        for b in data["batches"]:
            self.assertEqual(len(b["rounds"]), 2)
            self.assertEqual([list(r["options"]) for r in b["rounds"][0]["tasks"]], b["preview"])
            self.assertEqual(b["rounds"][0]["interaction"], 0 if len(b["spec"]["factors"]) == 2 else None)
            rows = [r for rnd in b["rounds"] for r in rnd["tasks"]]
            receipts = [e["run"] for e in events if e.get("batch") == b["id"] and e["title"] == "verified"]
            self.assertCountEqual(receipts, [r["id"] for r in rows])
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

    def test_shared_control_has_separate_receipts_but_no_solver_or_duplicate_memory(self):
        from agent.research.autoresearch import native, meter
        ref = dict(candidate_id="base", run_id="prepared")
        audit = dict(interval_minutes=10)
        base = dict(run=ref, run_result=dict(audit=audit))
        save_json(self.source/"state.json", dict(status="ready", baseline=base))
        idf, sql = self.root/"in.idf", self.root/"eplusout.sql"
        idf.write_text("original")
        sql.write_text("verified")
        h = fingerprint(idf)
        self.env.update(score=55., geometry=dict(idf_sha256=h))
        run = SimpleNamespace(**ref, audit=audit, settings=dict(weather_sha256=h, solver_sha256=h))
        ctx = (self.source, dict(case=dict(resilience_index="SET"), score_method={}), run, sql, idf,
               idf, idf, {o["id"]:o for o in self.candidates})
        result = dict(metrics={"zones":{}}, scores={"SET":55.}, audit=audit)
        record = dict(metrics=result["metrics"], hashes=dict(idf=h, sql=fingerprint(sql)))
        self.enterContext(patch.object(campaign, "native_orchestrator", native.native_orchestrator))
        self.enterContext(patch.object(native.physics_matrix, "native_context", return_value=ctx))
        self.enterContext(patch.object(native, "evaluation_input", return_value=(record, "metrics")))
        self.enterContext(patch.object(native.physics_matrix, "measure", return_value=result))
        solver = self.enterContext(patch.object(native.physics_matrix, "prepare_solver")).return_value
        def solve(choices):
            self.assertTrue(choices)
            return dict(options=[o["id"] for o in choices], cache_hit=False, inputs={"in.idf":h},
                        outputs={"in.idf":h}, **result)
        solver.side_effect = solve
        identity, path = self.prepare()
        campaign.work(STUDY, identity)
        item = campaign.view(STUDY, identity)
        self.assertEqual(item["status"], "completed")
        tasks = [t for b in item["batches"] for rnd in b["rounds"] for t in rnd["tasks"]]
        self.assertEqual([t["control_ref"] for t in tasks if not t["options"]], [ref, ref])
        self.assertEqual(solver.call_count, len(tasks)-2)
        self.assertEqual(item["batches"][0]["contrasts"][0]["interaction"], 0)
        self.assertEqual(campaign.recall(STUDY, self.env["digest"], [A,B])[0]["total"], len(tasks)-1)
        events = [json.loads(row) for _,row in activity_after(path,0)]
        self.assertEqual(sum(e["title"]=="reuse_control" for e in events), 2)
        self.assertEqual(sum(e["title"]=="simulate" for e in events), solver.call_count)
        for entry in meter.usage(path,"completed")["runs"]:
            if entry["run"]=="r1-1":
                self.assertEqual(entry["simulation_s"], 0)
        record["hashes"]["idf"] = "b"*64
        bad, _ = self.prepare()
        campaign.work(STUDY, bad)
        self.assertEqual(campaign.view(STUDY,bad)["status"], "failed")
        base["run_result"]["audit"] = dict(interval_minutes=1)
        save_json(self.source/"state.json", dict(status="ready", baseline=base))
        _, changed = self.prepare()
        self.assertTrue(all("control_ref" not in b for b in read_json(changed/"program.json")["batches"]))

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
            self.assertFalse(call.kwargs["english_only"])
            tool = call.kwargs["tools"][0]
            row = "Hypothesis" if tool["name"] == "save_research_agenda" else "BatchSpec"
            field = tool["parameters"]["$defs"][row]["properties"]["factors"]
            self.assertEqual(field["items"]["enum"], [A, B])
            self.assertTrue(field["uniqueItems"])
            self.assertEqual(field["maxItems"], 2)
        bad = dict(REQUEST, grants=[A,A])
        with self.assertRaisesRegex(ModelError, "研究授权.*重复.*window_glazing"):
            campaign.create(STUDY, bad)
        model.stream.side_effect = [reply("save_research_agenda",agenda)]
        with self.assertRaisesRegex(ModelError, "模型假设 H1.*未获授权.*roof_insulation"):
            campaign.create(STUDY, dict(req, grants=[A]))
        field = model.stream.call_args.kwargs["tools"][0]["parameters"]["$defs"]["Hypothesis"]["properties"]["factors"]
        self.assertEqual(field["items"]["enum"], [A])
        self.assertEqual(field["maxItems"], 1)

    def test_planner_resolves_known_names_once_and_keeps_scope_on_redo(self):
        req = dict(REQUEST, profile="provider", model="example")
        self.enterContext(patch.object(planning, "list_chat_models", return_value=[SimpleNamespace(**req)]))
        model = self.enterContext(patch.object(planning, "open_model")).return_value.__enter__.return_value
        self.env["measures"][0]["labels"] = ["外窗玻璃", "Window glazing"]
        agenda, _ = planning.plan(planning.PlanRequest(**REQUEST), self.env, [])
        agenda.hypotheses[0].factors = ["外窗玻璃", A, B, B]
        agenda.hypotheses[1].factors = ["Window glazing"]

        def reply():
            call = ToolRequest(name="save_research_agenda", arguments=agenda.model_dump_json())
            return ModelTurn(text="", calls=[call], continuation=[])

        corrected = reply()
        agenda.hypotheses[1].factors = [A, C]
        model.stream.side_effect = [reply(), corrected]
        original = campaign.action(STUDY, dict(action="start_plan", request=req))["current"]["id"]
        path = campaign.folder(STUDY, original)
        from time import sleep
        for _ in range(200):
            if campaign.status(path) == "failed":
                break
            sleep(.01)
        self.assertRegex(campaign.view(STUDY, original)["error"], "模型假设 H2.*未获授权.*wall_insulation")
        self.assertFalse((path/"agenda.json").exists())
        self.assertEqual(model.stream.call_count, 1)
        revision = campaign.action(STUDY, dict(action="start_plan", campaign=original))["current"]["id"]
        item = self.settled(revision)
        self.assertEqual([h["factors"] for h in item["agenda"]["hypotheses"]], [[A,B], [A], [B]])
        self.assertEqual(item["parent"], original)
        self.assertEqual(campaign.status(path), "failed")
        self.assertEqual(model.stream.call_count, 2)
        events = [json.loads(row)["title"] for _, row in activity_after(campaign.folder(STUDY, revision), 0)]
        self.assertEqual(events[-3:], ["normalize_factors", "normalize_factors", "save_research_agenda"])

    def test_selected_metrics_and_language_reach_model_and_live_activity(self):
        request = dict(REQUEST, profile="provider", model="example", language="en", report_metrics=["peak_index_c"])
        self.enterContext(patch.object(planning, "list_chat_models", return_value=[SimpleNamespace(**request)]))
        model = self.enterContext(patch.object(planning, "open_model")).return_value.__enter__.return_value
        agenda, _ = planning.plan(planning.PlanRequest(**dict(REQUEST, language="en")), self.env, [])
        self.assertIn("interaction", agenda.hypotheses[0].statement)
        path = campaign.folder(STUDY, "a"*32)

        def stream(messages, emit, *, english_only, tools):
            self.assertTrue(english_only)
            self.assertEqual(json.loads(messages[1]["content"])["focus_metrics"], ["peak_index_c"])
            emit({"kind": "summary", "text": "**Testing** glazing"})
            self.assertFalse((path/"agenda.json").exists())
            self.assertEqual(json.loads(list(activity_after(path, 0))[-1][1])["text"], "**Testing** glazing")
            call = ToolRequest(name=tools[0]["name"], arguments=agenda.model_dump_json())
            return ModelTurn(text="", calls=[call], continuation=[])

        model.stream.side_effect = stream
        data = campaign.action(STUDY, dict(action="plan", trace=path.name, request=request))
        self.assertEqual(data["current"]["id"], path.name)
        self.assertEqual(data["current"]["request"]["report_metrics"], ["peak_index_c"])
        for metrics in ([], ["HI"], ["peak_index_c", "peak_index_c"]):
            with self.assertRaises(ValueError):
                planning.PlanRequest(**dict(request, report_metrics=metrics))

    def test_campaign_curve_uses_verified_control_in_the_selected_batch(self):
        save_json(self.source/"state.json", dict(status="ready", baseline=dict(run={})))
        start = datetime(2026, 8, 9)
        window = start, start + timedelta(hours=24), start + timedelta(hours=96)
        base = SimpleNamespace(zones=["A", "B"], outage_window=lambda: window)
        tasks = []
        for name, opts in (("r1-1", []), ("r1-2", [A])):
            sql = self.root/"workbench"/name/"eplusout.sql"
            sql.parent.mkdir(parents=True)
            sql.write_text(name)
            artifact = self.root/"workbench"/(name+".json")
            save_json(artifact, {"folder": display_path(sql.parent), "outputs": {"eplusout.sql": fingerprint(sql)}})
            tasks.append(dict(status="verified", id=name, options=opts, artifact=display_path(artifact),
                              audit={"interval_minutes": 10}))
        item = dict(limits=LIMITS, batches=[dict(id="B01", rounds=[dict(tasks=tasks)])])
        with (patch.object(campaign, "view", return_value=item),
              patch("agent.research.outage_curve.load_simulation_result", return_value=base),
              patch("agent.research.outage_curve.read_curve", return_value=(30.0,)) as read):
            def curve():
                return campaign_curve(STUDY, "a"*32, "B01", "r1-2", "A", "SET")
            result = curve()
            self.assertEqual((result["start_hour"], result["end_hour"]), (-24, 48))
            self.assertEqual([call.args[0].parent.name for call in read.call_args_list], ["r1-1", "r1-2"])
            self.assertEqual(read.call_args.args[2], ("A",))
            tasks[0]["status"] = "pending"
            with self.assertRaises(ModelError):
                curve()
            tasks[0]["status"] = "verified"
            sql.write_text("changed")
            with self.assertRaises(ModelError):
                curve()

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
        self.assertEqual(len(make(dict(factors=[C])).preview()),2)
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

    def settled(self, identity):
        from time import monotonic, sleep
        deadline = monotonic() + 4
        while monotonic() < deadline:
            item = campaign.view(STUDY, identity)
            if item["status"] not in {"planning", "designing", "paused"}:
                self.assertNotIn(item["status"], ("failed", "interrupted"), item.get("error"))
                return item
            sleep(.01)
        self.fail("Stage did not finish")

    def test_pause_reload_resume_plan_and_design(self):
        from threading import Event
        from time import sleep
        for op, method, filename in (("start_plan","plan","agenda"), ("start_design","propose","program")):
            entered, release = Event(), Event()
            original = getattr(campaign, method)

            def delayed(*args, **kwargs):
                entered.set()
                self.assertTrue(release.wait(3))
                return original(*args, **kwargs)

            with patch.object(campaign, method, side_effect=delayed):
                payload = dict(action=op, request=REQUEST, name="住宅热韧性改造措施", limits=LIMITS)
                if op == "start_design":
                    payload["campaign"] = identity
                data = campaign.action(STUDY, payload)
                identity = data["current"]["id"]
                self.assertRegex(data["current"]["name"], r"^住宅热韧性改造措施\d{8}$")
                self.assertTrue(entered.wait(2))
                campaign.action(STUDY, dict(action="pause",campaign=identity))
                release.set()
                sleep(.05)
                self.assertEqual(campaign.dashboard(STUDY, identity)["current"]["status"], "paused")
                self.assertFalse((campaign.folder(STUDY, identity)/f"{filename}.json").exists())
                campaign.action(STUDY, dict(action="resume",campaign=identity))
                completed = self.settled(identity)
                self.assertIn(filename if method == "plan" else "batches", completed)

    def test_revisions_retain_selected_research_without_polluting_a_new_one(self):
        original, path = self.prepare()
        campaign.work(STUDY, original)
        digest = fingerprint(path/"program.json")
        other = campaign.action(STUDY, dict(action="start_plan", request=REQUEST))["current"]
        self.assertFalse(self.settled(other["id"])["history"])
        revision = campaign.action(STUDY, dict(action="start_plan", campaign=original, goal="Follow up"))["current"]
        item = self.settled(revision["id"])
        self.assertEqual(item["history"][0]["campaign"], original)
        self.assertGreater(item["history"][0]["total"], 0)
        self.assertEqual(item["request"]["goal"], "Follow up")
        renewed = campaign.action(STUDY, dict(action="start_design", campaign=original,
                                               limits=dict(LIMITS, seed=18)))["current"]
        item = self.settled(renewed["id"])
        self.assertEqual(item["limits"]["seed"], 18)
        self.assertEqual(item["family"], original)
        self.assertNotEqual(item["id"], original)
        self.assertEqual(fingerprint(path/"program.json"), digest)
        self.assertEqual(campaign.status(path), "completed")

    def test_replay_preserves_round_rows_and_batch_seed_in_fresh_ledgers(self):
        identity, path = self.prepare()
        campaign.work(STUDY, identity)
        source = campaign.view(STUDY, identity)["batches"][1]

        def launch(study, key, lock, digest):
            save_json(campaign.folder(study, key)/"result.json", dict(status="queued", program_sha256=digest))
            campaign.work(study, key)

        with patch.object(campaign, "launch", side_effect=launch):
            for number in (None, 2):
                result = campaign.action(STUDY, dict(action="replay", campaign=identity, batch="B02",
                                         round=number, digest=fingerprint(path/"program.json")))["current"]
                self.assertEqual(result["status"], "completed", result.get("error"))
                self.assertEqual(len(result["batches"]), 1)
                batch = result["batches"][0]
                self.assertEqual(batch["seed"], source["seed"])
                self.assertNotEqual(batch["session"], source["session"])
                expected = source["rounds"] if not number else [source["rounds"][1]]
                options = lambda rounds: [[t["options"] for t in r["tasks"]] for r in rounds]
                self.assertEqual(options(batch["rounds"]), options(expected))
            self.assertEqual(len(campaign.recall(STUDY, self.env["digest"], [A,B])), 1)
            root, = self.tree(identity)
            self.assertEqual(root["revision"], identity)
            designs = [d for plan in root["children"] for d in plan["children"]]
            repeats = [d for d in designs if d["replay"]]
            self.assertEqual(len(repeats), 2)
            self.assertTrue(all(not d.get("note") for d in repeats))
            self.assertAlmostEqual(root["usage"]["simulation_s"], sum(d["usage"]["simulation_s"] for d in designs))
            with self.assertRaises(ModelError):
                campaign.action(STUDY, dict(action="replay",campaign=identity,batch="B02",round=55,
                                            digest=fingerprint(path/"program.json")))

    def test_usage_records_provider_estimate_retries_and_parallel_rounds(self):
        from agent.research.autoresearch.meter import usage
        request = dict(REQUEST, profile="provider", model="example")
        self.enterContext(patch.object(planning, "list_chat_models", return_value=[SimpleNamespace(**request)]))
        client = self.enterContext(patch.object(planning, "open_model")).return_value.__enter__.return_value
        agenda, _ = planning.plan(planning.PlanRequest(**REQUEST), self.env, [])
        program = Program(batches=[BatchSpec(**SPEC), BatchSpec(**dict(SPEC, tool="lhs"))])

        def stream(messages, emit, *, tools, **kwargs):
            planner = tools[0]["name"] == "save_research_agenda"
            emit(dict(kind="model_retry",text="retry"))
            call = ToolRequest(name=tools[0]["name"],arguments=(agenda if planner else program).model_dump_json())
            return ModelTurn(text="",calls=[call],continuation=[],
                             usage=dict(input=30,output=9,cached_input=2) if planner else None)

        client.stream.side_effect = stream
        identity, path = self.prepare(request)
        campaign.work(STUDY, identity)
        data = usage(path, "completed")
        for key in ("B01", "B02", "revision"):
            self.assertEqual(read_json(path/"memory"/(key+".json"))["mode"], "fallback")
        self.assertEqual((data["requests"],data["coverage"],data["estimated_calls"],data["retries"]), (5,1,4,5))
        self.assertEqual((data["total"],data["cached_input"]), (39,2))
        self.assertGreater(data["estimated_totals"]["total"],39)
        rounds = [r for r in data["rows"] if r["round"]]
        self.assertEqual(len(rounds),4)
        self.assertTrue(all(r["requests"] == 0 and r["elapsed_s"] >= 0 for r in rounds))
        self.assertAlmostEqual(sum(r["simulation_s"] for r in rounds),data["simulation_s"])
        self.assertAlmostEqual(sum(r["elapsed_s"] for r in data["rows"] if not r["batch"]),data["elapsed_s"])

    def test_pause_execution_defers_new_solves_until_resume(self):
        from threading import Event, Thread
        from time import sleep
        identity, path = self.prepare()
        called = Event()
        original = self.bind
        def observe(*args, **kwargs):
            called.set()
            return original(*args, **kwargs)
        with patch.object(campaign,"native_orchestrator",side_effect=observe):
            campaign.action(STUDY,dict(action="pause",campaign=identity))
            thread = Thread(target=campaign.work,args=(STUDY,identity))
            thread.start()
            try:
                sleep(.05)
                self.assertEqual(campaign.view(STUDY,identity)["status"],"paused")
                self.assertFalse(called.is_set())
            finally:
                campaign.action(STUDY,dict(action="resume",campaign=identity))
                thread.join(4)
            self.assertTrue(called.is_set())
            self.assertEqual(campaign.status(path),"completed")

    def test_prepare_and_plan_without_second_browser_request(self):
        from agent.research.autoresearch import meter, workflow
        save_json(self.source/"state.json", dict(status="ready", baseline_status="needed"))
        def prepare(*, prepare_only):
            self.assertTrue(prepare_only)
            save_json(self.source/"state.json", dict(status="ready", baseline_status="ready"))
        with patch("agent.research.outage_study.OutageDriver") as driver:
            driver.return_value.drive.side_effect = prepare
            identity = workflow.start(STUDY, dict(action="start_plan", request=REQUEST), prepare=True)
            item = self.settled(identity)
            driver.return_value.drive.assert_called_once_with(prepare_only=True)
        self.assertEqual(item["status"], "planned")
        usage = meter.usage(campaign.folder(STUDY, identity), "planned", dict(simulation_s=12, elapsed_s=14))
        self.assertEqual(usage["simulation_s"], 12)
        self.assertTrue(any(r["stage"] == "baseline" and not r.get("reused") for r in usage["rows"]))

    def test_meter_excludes_pauses_idle_gaps_and_does_not_claim_missing_tokens(self):
        from agent.research.autoresearch.meter import usage
        identity = campaign.create(STUDY, REQUEST)
        path = campaign.folder(STUDY, identity)
        zero = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
        events = [(0,"planner","planning"), (1,"planner","baseline_ready"), (3,"planner","paused"),
                  (15,"planner","resumed"), (22,"planner","save_research_agenda"),
                  (120,"orchestrator","designing"), (121,"orchestrator","model_start"),
                  (123,"orchestrator","model_end"), (124,"orchestrator","failed")]
        with (path/"events.jsonl").open("w") as f:
            for offset, stage, name in events:
                print(json.dumps(dict(time=(zero+timedelta(seconds=offset)).isoformat(), stage=stage,
                                      title=name,duration_ms=2000)),file=f)
        meter = usage(path,"failed")
        self.assertEqual(meter["elapsed_s"],14)
        self.assertEqual(meter["requests"],1)
        self.assertEqual(meter["model_s"],2)
        self.assertIsNone(meter["total"])
        self.assertTrue(meter["rows"][1]["reused"])

    def test_dead_stage_is_not_reported_as_paused_or_still_running(self):
        identity = campaign.create(STUDY, REQUEST)
        path = campaign.folder(STUDY, identity)
        (path/"pause").touch()
        save_json(path/"stage.json", dict(phase="designing", status="running", arguments=LIMITS))
        self.assertEqual(campaign.view(STUDY,identity)["status"], "interrupted")
        with self.assertRaises(ModelError):
            campaign.action(STUDY,dict(action="resume",campaign=identity))
        campaign.action(STUDY,dict(action="start_design",campaign=identity,limits=LIMITS))
        self.assertEqual(self.settled(identity)["status"],"designed")

    def tree(self, family=None):
        from agent.research.autoresearch import hierarchy, meter
        records = campaign.listing(STUDY)
        for r in records:
            r.update(meter.usage(campaign.folder(STUDY,r["id"]),r["status"]))
        return hierarchy.project(records,family)

    def test_research_tree_endpoint_filters_family_and_matches_usage(self):
        from unittest.mock import Mock
        from agent.ui.web import WorkbenchHandler
        identity, _ = self.prepare()
        campaign.work(STUDY, identity)
        self.prepare()
        self.enterContext(patch("agent.ui.web.batches", return_value=[dict(id=STUDY, kind="outage")]))
        self.enterContext(patch("agent.research.usage.batch_snapshot", return_value=dict(studies=[], errors=[])))

        def get(url):
            handler = Mock(path=url)
            WorkbenchHandler.do_GET(handler)
            code, data = handler.reply.call_args.args
            self.assertEqual(code, 200)
            return json.loads(json.dumps(data))

        root, = get("/api/research-tree?family="+identity)["roots"]
        self.assertEqual(root["key"], identity)
        node = root
        for level in ("plan", "design", "batch", "round", "run"):
            child = node["children"][0]
            self.assertEqual(child["level"], level)
            self.assertTrue(child["key"].startswith(node["key"]+"/"))
            node = child
        costs = get("/api/research-usage")["campaigns"]
        self.assertEqual(len(costs), 2)
        record = next(row for row in costs if row["id"] == identity)
        for field in ("requests", "total", "simulation_s", "elapsed_s"):
            self.assertEqual(root["usage"][field], record[field])

    def test_legacy_agenda_without_metric_selection_keeps_verified_runs(self):
        identity, path = self.prepare()
        campaign.work(STUDY, identity)
        agenda = read_json(path/"agenda.json")
        agenda["request"].pop("report_metrics")
        save_json(path/"agenda.json", agenda)
        before = fingerprint(path/"agenda.json")
        root, = self.tree(identity)
        design = root["children"][0]["children"][0]
        self.assertNotIn("unavailable", design)
        self.assertEqual(design["children"][0]["children"][0]["children"][0]["status"], "verified")
        prior = campaign.recall(STUDY, self.env["digest"], [A, B], identity)
        self.assertTrue(prior[0]["observations"])
        self.assertEqual(fingerprint(path/"agenda.json"), before)

    def test_research_tree_local_summary_run_costs_and_families(self):
        identity, path = self.prepare()
        campaign.work(STUDY, identity)
        second = campaign.action(STUDY, dict(action="start_plan", campaign=identity, goal="Revised"))["current"]
        item = self.settled(second["id"])
        self.assertIn("research",item["history"][0]["memory"])
        another = campaign.action(STUDY, dict(action="start_plan", request=REQUEST))["current"]
        self.assertEqual(self.settled(another["id"])["history"],[])
        self.assertEqual(len(self.tree()),2)
        root, = self.tree(identity)
        self.assertEqual(root["revision"],identity)
        self.assertEqual(root["mode"], "local")
        plan, next_plan = root["children"]
        self.assertEqual(next_plan["goal"],"Revised")
        design, = plan["children"]
        self.assertEqual(len(design["children"]),2)
        runs = [run for b in design["children"] for rnd in b["children"] for run in rnd["children"]]
        self.assertEqual(len(runs),len({r["key"] for r in runs}))
        self.assertTrue(all(r["level"]=="run" and r["score"] and r["artifact"] for r in runs))
        self.assertAlmostEqual(root["usage"]["simulation_s"], sum(r["usage"]["simulation_s"] for r in runs))
        self.assertAlmostEqual(root["usage"]["elapsed_s"],sum(p["usage"]["elapsed_s"] for p in root["children"]))
        self.assertEqual(root["usage"]["requests"],0)
        self.assertEqual(next_plan["sources"],[identity])
        self.assertTrue(all(b["note"]["sources"] for b in design["children"]))
        note = path/"memory/revision.json"
        snapshot = read_json(note)
        snapshot["notes"]["research"]["conclusion"]="tampered"
        save_json(note,snapshot)
        self.assertIsNone(campaign.recall(STUDY,self.env["digest"],[A,B])[0]["memory"])

    def test_online_reflection_rewrites_with_citations_and_charges_once(self):
        request = dict(REQUEST,profile="provider",model="example")
        self.enterContext(patch.object(planning,"list_chat_models",return_value=[SimpleNamespace(**request)]))
        model = self.enterContext(patch.object(planning,"open_model")).return_value.__enter__.return_value
        agenda,_ = planning.plan(planning.PlanRequest(**REQUEST), self.env, [])
        program = Program(batches=[BatchSpec(**SPEC)])
        history = []

        def stream(messages, emit, *, tools, **kwargs):
            name=tools[0]["name"]
            data=json.loads(messages[1]["content"])
            def note(ref):
                return dict(conclusion="Finding "+str(len(history)),lesson="Keep paired controls",
                            pending="Repeat on holdout",sources=[ref],assessment="inconclusive")
            if name == "save_research_agenda":
                payload = agenda.model_dump()
            elif name == "design_experiments":
                payload = program.model_dump()
            elif name == "reflect_revision":
                history.append(data["previous"])
                payload = {k:note("B01") for k in ("research","design","plan")}
            else:
                payload = dict(batch=note("r1-2"),rounds=[dict(number=i,**note(f"r{i}-2")) for i in [1,2]])
            return ModelTurn(text="",continuation=[],usage=dict(input=12,output=4,cached_input=1),
                             calls=[ToolRequest(name=name,arguments=json.dumps(payload))])
        model.stream.side_effect=stream
        limits=dict(LIMITS,batches=1,parallel=1)
        identity,path=self.prepare(request,limits)
        campaign.work(STUDY,identity)
        root,=self.tree(identity)
        self.assertEqual(root["mode"],"model")
        self.assertEqual(root["usage"]["total"],64)
        self.assertEqual(root["usage"]["requests"],4)
        self.assertEqual(root["usage"]["cached_input"],4)
        first=read_json(path/"memory/revision.json")
        new=campaign.action(STUDY,dict(action="start_design",campaign=identity,limits=limits))["current"]["id"]
        self.settled(new)
        p=campaign.folder(STUDY,new)
        save_json(p/"result.json",dict(status="queued",program_sha256=fingerprint(p/"program.json")))
        campaign.work(STUDY,new)
        root,=self.tree(identity)
        self.assertEqual(root["revision"],new)
        plan,=root["children"]
        self.assertEqual(len(plan["children"]),2)
        self.assertEqual(root["usage"]["total"],112)
        self.assertEqual(root["usage"]["requests"],7)
        self.assertEqual(history[1][0]["notes"],first["notes"])
        self.assertEqual(read_json(path/"memory/revision.json"),first)
        self.assertNotEqual(root["note"],first["notes"]["research"])
        self.assertEqual(plan["children"][1]["reflection"]["total"],16)
        batch=plan["children"][1]["children"][0]
        self.assertEqual(batch["reflection"]["total"],16)
        self.assertEqual(batch["children"][0]["note"]["sources"],["r1-2"])

    def test_missing_evidence_fails_closed_and_keeps_usage(self):
        identity,path=self.prepare()
        campaign.work(STUDY,identity)
        item=campaign.view(STUDY,identity)
        task=item["batches"][0]["rounds"][0]["tasks"][0]
        target=workspace_path(task["artifact"])
        save_json(target,dict(read_json(target),scores={"SET":-10}))
        root,=self.tree(identity)
        self.assertTrue(root["children"][0]["children"][0]["unavailable"])
        self.assertNotIn("note",root)
        self.assertIsNotNone(root["usage"])

    def test_parallel_reflections_have_independent_clocks(self):
        from agent.research.autoresearch.meter import usage
        zero=datetime.fromisoformat("2026-01-01T00:00:00+00:00")
        with (self.root/"events.jsonl").open("w") as f:
            for second,batch,name in [(0,"B01","model_start"),(3,"B02","model_start"),
                                      (5,"B01","model_end"),(9,"B02","model_end")]:
                print(json.dumps(dict(time=(zero+timedelta(seconds=second)).isoformat(),stage="executor",
                                      batch=batch,reflection=batch,title=name,duration_ms=10000,
                                      usage=dict(input=10,output=1))),file=f)
        data=usage(self.root,"completed")
        self.assertEqual((data["elapsed_s"],data["model_s"],data["total"]),(9,11,22))
        self.assertEqual(data["reflections"]["B01"]["model_s"],5)
        self.assertEqual(data["reflections"]["B02"]["model_s"],6)
