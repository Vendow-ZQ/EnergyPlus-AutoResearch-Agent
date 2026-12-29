"""Guard research isolation, crash checkpoints and native screening integrity."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.energyplus.catalog import ModelError
from agent.energyplus.measure_options import candidate
from agent.llm.stream import token_usage
from agent.research import memory
from agent.research.compare_fidelity import compare
from agent.research.objectives import validate_criteria, rank_air
from agent.research.outage_study import OutageDriver, OutageSettings, ScenarioFailed
from agent.research.physics_matrix import aggregate_weather, factorial, patch as patch_idf, material_key
from agent.research.retrofit_options import model_card, public_option
from agent.research.store import save_json


def glass(value):
    target = dict(name="building", scope="whole_building", object_id="windows", count=1,
                  members=[dict(name="W", zone="Z", object_id="private", glazing=dict(
                      u_factor=4, shgc=.5, visible_transmittance=.6))])
    return candidate("window_glazing", target, "shgc", value, .5, "1")


class ResearchPipeline(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.case = dict(model_id="building", revision="version", weather_id="weather", outage_date="2026-08-09",
                         resilience_index="SET", max_rounds=2, zones=["Z"])
        self.a, self.b = glass(.35), glass(.25)
        self.contract = dict(case=self.case, candidates=[self.a, self.b], baseline_sha256="hash",
                             baseline={}, measure_scope="whole_building", planner={"policy": "model"},
                             planner_evidence_version=3)

    def driver(self, **options):
        d = OutageDriver.__new__(OutageDriver)
        d.folder = self.root
        d.state_path = self.root / "state.json"
        d.settings = OutageSettings(**self.case, **options)
        d.cancel_file = self.root / ".stop"
        d.baseline, d.annual_baseline = Mock(), None
        d.frozen = self.contract
        d.state = {"study_id": "study", "rounds": [], "baseline": {"run": {}, "metrics": {}}}
        return d

    def test_v4_preregistration_precedes_build_and_blocks_rewriting(self):
        self.contract["planner_evidence_version"] = 4
        d = self.driver()
        d.ask = Mock(return_value=json.dumps(dict(candidate_id=self.a["id"], hypothesis="h",
                                                   reason="r", expected_delta=1.25)))
        with patch("agent.research.outage_study.load_simulation_result"):
            step = d.plan()
        self.assertIn("design", d.ask.call_args.args[-1])
        self.assertEqual(step["test"]["expected_delta"], 1.25)
        d.state.update(rounds=[step], contract_digest=memory.digest(d.frozen))
        d.build_round_model = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            d.run_round(step)
        saved = json.loads((self.root/"tests/round-1.json").read_text())
        self.assertEqual(saved["hypothesis"], "h")
        step["hypothesis"] = "rewritten"
        with self.assertRaises(ScenarioFailed):
            d.run_round(step)
        d.build_round_model.assert_called_once()

    def test_v4_masking_and_invalid_forecast(self):
        self.contract["planner_evidence_version"] = 4
        for feedback in ("masked", "full"):
            d = self.driver(feedback=feedback)
            d.ask = Mock(return_value=json.dumps(dict(candidate_id=self.a["id"], hypothesis="h",
                                                       reason="r", expected_delta=True)))
            with patch("agent.research.outage_study.load_simulation_result"):
                if feedback == "masked":
                    self.assertIsNone(d.plan()["test"]["expected_delta"])
                    self.assertNotIn("design", d.ask.call_args.args[-1])
                else:
                    with self.assertRaises(ModelError):
                        d.plan()

    def test_design_sign_change_and_negative_control(self):
        from agent.research.experiment_design import propose
        c, other = glass(.30), glass(.2)
        prior = [dict(option_id=o["id"], round=i, score={"delta":v})
                 for i,(o,v) in enumerate([(self.a,-1),(self.b,1)], 1)]
        result = propose({}, candidates=[self.a,self.b,c,other], prior=prior, transfer=None, available=[c,other])
        self.assertEqual(result["shortlist"][0]["id"], c["id"])
        self.assertEqual(result["shortlist"][0]["goal"], "narrow_sign_change")
        self.assertEqual(result["untried"], 2)

    def test_optimization_uses_measured_edges_and_keeps_other_directions(self):
        from agent.research.retrofit_options import decision_pool

        gap, colder, hotter = glass(.30), glass(.20), glass(.40)
        roof = candidate("roof_insulation", {"scope":"whole_building", "object_id":"roof",
                         "name":"roof", "members":[{"name":"R"}], "count":1}, "thickness", .075, .03, "m")
        self.contract["case"]["search_goal"] = "improve"
        self.contract["candidates"] += [gap, colder, hotter, roof]
        prior = [dict(option_id=o["id"], phase="completed", score={"delta":s})
                 for o,s in ((self.b,3), (self.a,1))]
        choices, blocked = decision_pool(self.contract, prior)
        self.assertEqual({o["id"] for o in choices}, {gap["id"], colder["id"], roof["id"]})
        self.assertEqual(blocked[hotter["id"]],
                         {"edge":self.a["id"], "comparison":self.b["id"], "outward":1})
        for overrides in ({"search_goal":"characterize"}, {"feedback":"masked"},
                          {"annual":{"enabled":True}}, {"manual_order":[hotter["id"]]}):
            case = {**self.case, **overrides}
            choices, blocked = decision_pool(dict(self.contract, case=case), prior)
            self.assertIn(hotter, choices)
            self.assertFalse(blocked)

    def test_optimization_ends_early_if_only_declining_options_remain(self):
        hotter = glass(.40)
        self.contract["case"]["search_goal"] = "improve"
        self.contract["candidates"].append(hotter)
        d = self.driver()
        d.state.update(status="ready", max_rounds=3, rounds=[
            dict(round=n, option_id=o["id"], phase="completed", score={"delta":s})
            for n,(o,s) in enumerate(((self.b,3), (self.a,1)),1)])
        d.baseline_metrics = Mock()
        d.plan = Mock()
        d.run_round = Mock()
        with patch("agent.research.outage_study.tree_digest", return_value="hash"):
            d.drive()
        self.assertEqual(d.state["status"], "completed")
        self.assertEqual(d.state["stop_reason"], "declining_directions")
        self.assertEqual(len(d.state["rounds"]), 2)
        d.plan.assert_not_called()
        d.run_round.assert_not_called()

    def test_optimizer_rejects_a_model_choice_on_a_declining_edge(self):
        offered, deferred = glass(.20), glass(.40)
        self.contract["case"]["search_goal"] = "improve"
        self.contract["planner_evidence_version"] = 4
        self.contract["candidates"] += [offered, deferred]
        d = self.driver()
        d.state["rounds"] = [
            dict(option_id=o["id"], phase="completed", round=n, parameter=o["parameter"],
                 measure_type="window_glazing", score={"delta":s}, metrics=[])
            for n,(o,s) in enumerate(((self.b,3), (self.a,1)),1)]
        d.ask = Mock(return_value=json.dumps(dict(candidate_id=deferred["id"], reason="r",
                                                   hypothesis="h", expected_delta=1)))
        with patch("agent.research.outage_study.load_simulation_result"), self.assertRaises(ModelError):
            d.plan()
        evidence = d.ask.call_args.args[-1]
        self.assertEqual([c["candidate_id"] for c in evidence["candidates"][0]["choices"]], [offered["id"]])
        self.assertIn(deferred["id"], evidence["design"]["deferred_outward_options"])

    def test_verdict_checks_scores_and_zone_regressions(self):
        from agent.research.experiment_design import verify
        spec = dict(option_id="A", endpoint="outage_score_delta", threshold=0, expected_delta=2)
        step = dict(option_id="A", score=dict(baseline=50,candidate=51,delta=1),
                    metrics=[dict(id="peak",zone="Z",status="worsened",delta=0.3)])
        verdict = verify({"test":spec}, step=step)
        self.assertEqual(verdict["prediction_error"], -1)
        self.assertTrue(verdict["direction_match"])
        self.assertEqual(verdict["regressions"], 1)
        self.assertIsNone(verdict["annual_regressions"])
        step["score"]["delta"] = 0
        with self.assertRaises(ModelError):
            verify({"test":spec}, step=step)

    def test_factorial_contrast_requires_matched_controls(self):
        from agent.research.replication import contrasts
        data = {():{"HI":50}, ("a",):{"HI":52}, ("b",):{"HI":53}, ("a","b"):{"HI":54}}
        self.assertEqual(contrasts(data)["a+b"], {"delta":{"HI":4},"interaction":{"HI":-1}})
        del data[("a",)]
        with self.assertRaises(KeyError):
            contrasts(data)

    def test_masking_is_applied_to_entire_planning_request(self):
        for mode in ("full", "masked"):
            d = self.driver(feedback=mode)
            step = dict(public_option(self.a), round=1, phase="completed", metrics=[{"delta": "SECRET"}],
                        assessment="SECRET", hypothesis="SECRET", score={"delta": "SECRET"},
                        annual={"metrics": ["SECRET"]}, physical_evidence={"outputs": [{"key": "SECRET"}]})
            d.state["rounds"].append(step)
            d.ask = Mock(return_value=json.dumps(dict(candidate_id=self.b["id"], hypothesis="h", reason="r")))
            with patch("agent.research.outage_study.load_simulation_result"):
                result = d.plan()
            self.assertEqual("SECRET" in json.dumps(d.ask.call_args.args), mode == "full")
            self.assertEqual(result["option_id"], self.b["id"])
            if mode == "masked":
                d.finish_assessment(step, "local comparison", {})
                self.assertEqual(d.ask.call_count, 1)
                self.assertEqual(step["assessment_source"], "program")

    def test_missing_and_invalid_reply_fallback_only_by_opt_in(self):
        for fault in [RuntimeError("quota"), TimeoutError(), "", "{}", '{"candidate_id":"other","hypothesis":"h","reason":"r"}']:
            for policy in ("reference", "pause"):
                d = self.driver(planner_failure=policy)
                d.ask = Mock(side_effect=fault) if isinstance(fault, Exception) else Mock(return_value=fault)
                with patch("agent.research.outage_study.load_simulation_result"):
                    if policy == "pause":
                        with self.assertRaises((ModelError, RuntimeError, TimeoutError)):
                            d.plan()
                    else:
                        self.assertEqual(d.plan()["planner_source"], "fallback")
                d.ask.assert_called_once()

    def test_resume_refuses_changed_params_and_wrong_run(self):
        d = self.driver()
        step = {"candidate_id": "one", "run_id": "outage"}
        d.tool = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            d.simulate(step)
        self.assertEqual(step["submit_calls"], 1)
        d.settings.zones = ["different"]
        with self.assertRaises(ScenarioFailed):
            d.simulate(step)
        d.settings.zones = ["Z"]
        step["run"] = dict(candidate_id="two", run_id="outage")
        with self.assertRaises(ScenarioFailed):
            d.simulate(step)
        d.tool.assert_called_once()

    def test_manual_and_masked_cannot_import(self):
        for extras in ({"feedback": "masked"}, {"manual_order": ["one", "two"]}):
            with self.assertRaises(ValueError):
                self.driver(memory_keys=["digest"], **extras)
        with self.assertRaises(ValueError):
            self.driver(manual_order=["one", "one"])
        d = self.driver(manual_order=[self.b["id"], self.a["id"]])
        self.assertEqual(d.plan()["option_id"], self.b["id"])

    def test_memory_scope_immutable_and_replay_not_double_counted(self):
        root = self.root / ".studies/.memory"
        root.mkdir(parents=True)
        record = dict(version=1, study_id="pilot", context="solver", scope=memory.scope(self.contract),
                      episodic=[dict(round=n, phase="completed", option_id=self.b["id"], score_delta=n) for n in (1, 2)])
        key = memory.digest(record)
        save_json(root / (key + ".json"), record)
        with self.assertRaisesRegex(ModelError, "Conflicting repeated"):
            memory.snapshot(self.contract, [key])
        record["episodic"][1]["score_delta"] = 1
        key = memory.digest(record)
        save_json(root / (key + ".json"), record)
        snapshot = memory.snapshot(self.contract, [key])
        self.assertEqual(snapshot["semantic"][0]["median_delta"], 1)
        self.assertEqual(snapshot["procedural"]["priority"], [self.a["id"]])
        self.assertEqual(snapshot["procedural"]["exclude"], [self.b["id"]])
        from agent.research.retrofit_options import available_options, selected_option
        frozen = {**self.contract, "transfer": snapshot}
        self.assertEqual(available_options(frozen, []), [self.a])
        with self.assertRaises(ModelError):
            selected_option(frozen, [], public_option(self.b))
        child = dict(record, study_id="child", parents=[key], episodic=[dict(round=1, phase="completed",
                     option_id=self.a["id"], score_delta=-1)])
        child_key = memory.digest(child)
        save_json(root / (child_key + ".json"), child)
        self.assertEqual(len(memory.snapshot(self.contract,[child_key])["semantic"]), 2)
        for changes in (dict(baseline_sha256="changed"), dict(case={**self.case, "feedback": "masked"}),
                        dict(case={**self.case, "start_hour": "12"}), dict(candidates=[self.a])):
            with self.assertRaises(ModelError):
                memory.snapshot({**self.contract, **changes}, [key])
        with self.assertRaises(ModelError):
            memory.snapshot(self.contract, [key, key])
        save_json(root / (key + ".json"), {**record, "study_id": "tampered"})
        with self.assertRaises(ModelError):
            memory.snapshot(self.contract, [key])

    def test_completed_memory_is_verified_and_used_only_when_enabled_and_matched(self):
        from agent.research.outage_study import drive_batch
        from agent.workspace import fingerprint

        folder = self.root / ".studies/pilot"
        folder.mkdir(parents=True)
        save_json(folder / "contract.json", self.contract)
        row = dict(round=1, option_id=self.a["id"], phase="completed", score_delta=2.5)
        save_json(folder / "state.json", dict(status="completed", rounds=[{**row, "score": {"delta": 2.5}}]))
        report = dict(issues=[], status="completed", completed=1, context_sha256="solver",
                      contract_sha256=fingerprint(folder / "contract.json"), rounds=[row],
                      tool_errors=[], model_retries=0, pauses=0)
        refresh = self.enterContext(patch("agent.research.reflection.refresh", return_value=None))
        with patch("agent.research.outage_study.OutageDriver"), patch.object(memory, "audit_batch", return_value=report) as audit:
            drive_batch("pilot", prepare_only=True)
            audit.assert_not_called()
            drive_batch("pilot")
            audit.assert_called_once_with("pilot")
            drive_batch("pilot")
            audit.assert_called_once()
            refresh.assert_called_once_with("pilot")
        selected = memory.automatic_snapshot(self.contract, "solver", "new")
        self.assertEqual(selected["source_batches"], ["pilot"])
        self.assertEqual(selected["semantic"][0]["median_delta"], 2.5)
        self.assertEqual(selected["procedural"]["exclude"], [])
        self.assertIsNone(memory.automatic_snapshot(self.contract, "other solver", "new"))
        self.assertIsNone(memory.automatic_snapshot(self.contract, "solver", "pilot"))
        masked = {**self.contract, "case": {**self.case, "feedback": "masked"}}
        self.assertIsNone(memory.automatic_snapshot(masked, "solver", "new"))
        driver = self.driver()
        driver.state["memory_snapshot"] = selected
        driver.ask = Mock(return_value=json.dumps(dict(candidate_id=self.a["id"], hypothesis="h", reason="r")))
        with patch("agent.research.outage_study.load_simulation_result"):
            driver.choose_option()
        self.assertEqual(driver.ask.call_args.args[-1]["prior_experiments"]["source_batches"], ["pilot"])
        self.assertEqual(driver.ask.call_args.args[-1]["prior_experiments"]["learning"], selected["learning"])
        self.assertEqual(selected["learning"]["pending_tests"][0]["id"], self.b["id"])
        memory.set_enabled("pilot", False)
        self.assertFalse(memory.memory_records()[0]["enabled"])
        self.assertIsNone(memory.automatic_snapshot(self.contract, "solver", "new"))
        memory.set_enabled("pilot", True)
        self.assertEqual(memory.automatic_snapshot(self.contract, "solver", "new"), selected)

    def publish(self, sid, option, delta):
        from agent.workspace import fingerprint
        folder = self.root / ".studies" / sid
        folder.mkdir(parents=True)
        save_json(folder / "contract.json", self.contract)
        row = dict(round=1, option_id=option["id"], phase="completed", score_delta=delta,
                   measure_type=option["type"], parameter=option["parameter"], hypothesis="h",
                   evaluation="e", metrics=[], score=dict(delta=delta, baseline=50, candidate=50+delta))
        save_json(folder / "state.json", dict(study_id=sid, status="completed", rounds=[row]))
        report = dict(issues=[], status="completed", completed=1, context_sha256="solver",
                      contract_sha256=fingerprint(folder / "contract.json"), rounds=[row],
                      tool_errors=[], model_retries=0, pauses=0)
        with patch.object(memory, "audit_batch", return_value=report):
            memory.archive(sid)
        return report

    def test_model_reflection_rewrites_resolves_and_feeds_next_decision(self):
        from agent.research import reflection, usage
        a, b = self.a["id"], self.b["id"]
        claim = dict(text="Test an adjacent value.", refs=[a])
        first = dict(conclusions=[dict(text="Lower SHGC helped.", refs=[a])], experience=[claim],
                     tested=[dict(option=a, text="Gain observed.")],
                     pending=[dict(option=b, against=a, **claim)])
        second = dict(conclusions=[dict(text="The earlier setting remained better.", refs=[a,b])],
                      experience=[dict(text="Avoid extrapolation.", refs=[b])],
                      tested=[dict(option=a, text="Best tested setting.")], pending=[])
        configured = SimpleNamespace(profile="default", model="test")
        self.enterContext(patch.object(reflection, "list_chat_models", return_value=[configured]))
        client = self.enterContext(patch.object(reflection, "open_model")).return_value.__enter__.return_value
        client.stream.side_effect = [SimpleNamespace(text=json.dumps(n), usage=dict(input=90, output=20))
                                     for n in (first, second)]
        self.publish("first", self.a, 2)
        original = reflection.refresh("first")
        self.assertEqual(original["status"], "ready")
        self.assertEqual(reflection.refresh("first"), original)
        self.assertEqual(client.stream.call_count, 1)
        self.publish("second", self.b, 1)
        updated = reflection.refresh("second")
        self.assertEqual(updated["previous"], original["version"])
        prompt = json.loads(client.stream.call_args.args[0][1]["content"])
        self.assertEqual(prompt["previous"], first)
        self.assertEqual(prompt["new_settings"], [b])
        recalled = memory.automatic_snapshot(self.contract, "solver", "new")
        notes = recalled["reflection"]
        self.assertEqual(notes["pending"], [])
        resolved = next(item for item in notes["tested"] if item["option"] == b)
        self.assertFalse(resolved["supported"])
        self.assertEqual(resolved["delta"], -1)
        self.assertTrue(resolved["prior_question"])
        self.assertEqual(memory.memory_view()["groups"][0]["notes"], notes)
        driver = self.driver()
        driver.state["memory_snapshot"] = recalled
        driver.ask = Mock(return_value=json.dumps(dict(candidate_id=a, hypothesis="h", reason="r")))
        with patch("agent.research.outage_study.load_simulation_result"):
            driver.choose_option()
        payload = driver.ask.call_args.args[-1]["prior_experiments"]
        self.assertEqual(payload["reflection"]["experience"], second["experience"])
        costs = usage.batch_snapshot()["studies"]
        self.assertEqual([item["total"] for item in costs], [110, 110])
        self.assertEqual(costs[0]["rounds"][-1]["round"], -2)
        memory.set_enabled("second", False)
        self.assertEqual(memory.automatic_snapshot(self.contract, "solver", "next")["reflection_version"],
                         original["version"])
        memory.set_enabled("second", True)
        memory.set_enabled("first", False)
        self.assertNotIn("reflection", memory.automatic_snapshot(self.contract, "solver", "next"))
        self.assertEqual(recalled["reflection_version"], updated["version"])

    def test_reflection_invalid_evidence_never_reaches_model_planning(self):
        from agent.research import reflection
        self.publish("pilot", self.a, 2)
        client = self.enterContext(patch.object(reflection, "open_model")).return_value.__enter__.return_value
        self.enterContext(patch.object(reflection, "writer", return_value=SimpleNamespace(profile="p", model="m")))
        claim = dict(text="Unsupported.", refs=[self.b["id"]])
        invalid = dict(conclusions=[claim], experience=[claim], tested=[dict(option=self.a["id"], text="ok")],
                       pending=[dict(option=self.b["id"], against="baseline", **claim)])
        client.stream.return_value = SimpleNamespace(text=json.dumps(invalid), usage=None)
        with self.assertLogs(reflection.__name__, "WARNING"):
            report = reflection.refresh("pilot")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(client.stream.call_count, 2)
        self.assertNotIn("reflection", memory.automatic_snapshot(self.contract, "solver", "new"))
        self.assertEqual(memory.memory_view()["groups"][0]["status"], "failed")

    def test_enabled_memory_sources_merge_and_disabled_sources_leave_both_views(self):
        from agent.research import evidence
        reports = {sid: self.publish(sid, option, delta)
                   for sid, option, delta in [("first", self.a, 1), ("second", self.b, 2), ("repeat", self.a, 1)]}
        group, = memory.memory_view()["groups"]
        self.assertEqual(len(group["verified"]), 2)
        self.assertEqual(group["status"], "pending")
        with patch.object(evidence, "audit_batch", side_effect=reports.__getitem__):
            self.assertEqual(evidence.ledger()["groups"][0]["tested"], 2)
            memory.set_enabled("second", False)
            matched, = evidence.ledger()["groups"]
            self.assertEqual(matched["tested"], 1)
            self.assertEqual({r["batch"] for r in matched["observations"]}, {"first", "repeat"})
            selected = memory.automatic_snapshot(self.contract, "solver", "next")
            self.assertEqual(set(selected["source_batches"]), {"first", "repeat"})
            self.assertEqual(selected["semantic"], memory.memory_view()["groups"][0]["verified"])
            self.assertEqual(selected["learning"]["pending_tests"][0]["id"], self.b["id"])
            memory.set_enabled("second", True)
            self.assertEqual(evidence.ledger()["groups"][0]["tested"], 2)

    def test_card_has_units_no_mutable_handles(self):
        card = model_card(self.contract["candidates"], ["z"])
        self.assertNotIn("private", json.dumps(card))
        self.assertEqual(card["window_glazing"]["glass"][0]["U_W_m2K"], 4)
        self.assertEqual(card["window_glazing"]["in_evaluation_zones"]["z"], 1)

    def test_only_named_layer_is_mutable(self):
        model = {"BuildingSurface:Detailed": {"Wall": dict(outside_boundary_condition="Outdoors", zone_name="Z")},
                 "FenestrationSurface:Detailed": {"W": dict(surface_type="Window", building_surface_name="Wall",
                                                          construction_name="C")},
                 "Construction": {"C": dict(outside_layer="G")},
                 "WindowMaterial:SimpleGlazingSystem": {"G": dict(u_factor=4, solar_heat_gain_coefficient=.5,
                                                                  visible_transmittance=.6)}}
        self.assertEqual(material_key(model, self.a), "G")
        model["Other"] = {"Other": dict(construction_name="C")}
        with self.assertRaises(ModelError):
            material_key(model, self.a)
        raw = "Material,\n  Insulation,\n  Smooth,\n  0.03,\n  0.04;\n"
        self.assertEqual(patch_idf(raw, "Material", "Insulation", .1), raw.replace("0.03", "0.1"))
        with self.assertRaises(ModelError):
            patch_idf(raw + raw, "Material", "Insulation", .1)

    def test_weather_cannot_smooth_real_variation(self):
        inp, out = self.root / "source.epw", self.root / "target.epw"
        rows = [["x"]]*6 + [["note", "1 minute zero-order subdivision of original 10 minute"], ["x","1","60"]]
        rows += [["2026","7","1","1",str(i)] + ["1"]*30 for i in range(1, 11)]
        for change in (False, True):
            if change:
                rows[-1][6] = "10"
            with inp.open("w") as file:
                csv.writer(file).writerows(rows)
            if change:
                with self.assertRaises(ModelError):
                    aggregate_weather(inp, out)
            else:
                aggregate_weather(inp, out)
                self.assertEqual(out.read_text().splitlines()[-1].split(",")[33], "10.0")

    def test_factorial_and_cost_constraints(self):
        cases = [[], ["A"], ["B"], ["A", "B"]]
        rows = [dict(options=ids, scores={"HI": score}) for ids, score in zip(cases, (10, 12, 13, 18))]
        effect = factorial(rows, "HI")["effects"][0]
        self.assertEqual((effect["interaction"], effect["roof_given_glazing"]), (3, 6))
        criteria = dict(air_threshold_c=28, threshold_basis="test", cost=dict(limit=5, source="fixture",
                        region="test", price_date="test", currency="CNY", totals={"A": 3, "B": 4}))
        with self.assertRaises(ModelError):
            validate_criteria(criteria, cases)
        criteria["cost"]["totals"]["A+B"] = 7
        validate_criteria(criteria, cases)
        self.assertEqual(rank_air([dict(options=["A"], air=dict(maximum_degree_hours=10)),
                                   dict(options=["B"], air=dict(maximum_degree_hours=1, feasible=False))]), [["A"]])

    def test_native_ten_minutes_keeps_weather_and_idf(self):
        from agent.research import physics_matrix as matrix
        model = {"Timestep": {"": {"number_of_timesteps_per_hour": 6}}}
        run = SimpleNamespace(audit={"interval_minutes": 10})
        idf = self.root / "base.idf"
        idf.write_text("Timestep,6;")
        weather = self.root / "native.epw"
        def prepare(minutes):
            return matrix.prepare_solver(self.root, self.root, run, {}, None, weather, idf, minutes, False, None)
        with patch.object(matrix, "convert_idf", return_value=model), patch.object(matrix, "aggregate_weather") as agg:
            self.assertIn(weather, prepare(10).args)
            agg.assert_not_called()
            self.assertEqual(matrix.build(idf.read_text(), model, [], 10), (idf.read_text(), model))
            with self.assertRaises(ModelError):
                prepare(1)

    def test_wrong_fidelity_or_trim_is_rejected(self):
        with self.assertRaises(ModelError):
            compare({"minutes": 10, "trim": True}, {"minutes": 1})

    def test_missing_usage_stays_unknown(self):
        self.assertIsNone(token_usage(None))
        self.assertEqual(token_usage(SimpleNamespace(input_tokens=3, output_tokens=6)),
                         dict(input=3, output=6, cached_input=None))

    def test_checkpoint_after_submission_waits_without_relaunch(self):
        d = self.driver()
        step = dict(candidate_id="draft", run_id="outage")
        job = SimpleNamespace(job_folder=self.root, state={"status": "completed"})
        d.tool = Mock(side_effect=[dict(candidate_id="draft", run_id="outage"), {"metrics": {}}])
        with patch("agent.research.outage_study.load_simulation_result", return_value=job), \
             patch("agent.research.outage_study.wait_for_job", side_effect=[SystemExit, None]):
            with self.assertRaises(SystemExit):
                d.simulate(step)
            self.assertEqual(d.simulate(step), {"metrics": {}})
        self.assertEqual(step["submit_calls"], 1)
        self.assertEqual([c.args[0] for c in d.tool.call_args_list],
                         ["run_experiment_simulation", "compute_experiment_metrics"])

    def test_recovery_during_review_does_not_rebuild(self):
        d = self.driver()
        step = dict(public_option(self.a), phase="reviewing", round=1, build={}, metrics=[],
                    score=dict(baseline=1, candidate=1, delta=0), reason="why")
        d.state["rounds"].append(step)
        d.simulate = Mock(side_effect=AssertionError)
        d.build_round_model = Mock(side_effect=AssertionError)
        d.ask = Mock(side_effect=[SystemExit, RuntimeError("quota")])
        with self.assertRaises(SystemExit):
            d.run_round(step)
        d.run_round(step)
        self.assertEqual((step["phase"], step["assessment_source"]), ("completed", "program"))

    def test_recover_after_plan_and_during_next_hypothesis(self):
        d = self.driver()
        d.frozen["baseline_policy"] = "prepare_first"
        d.state.update(status="ready", max_rounds=1, baseline_status="ready")
        d.require_prepared_baseline = Mock()
        d.review_previous = Mock()
        d.plan = Mock(side_effect=[dict(public_option(item), phase="planned", round=n, reason="why",
                                      candidate_id=f"candidate{n}") for n, item in enumerate([self.a, self.b],1)])
        d.run_round = Mock(side_effect=SystemExit)
        with patch("agent.research.outage_study.tree_digest", return_value="hash"):
            with self.assertRaises(SystemExit):
                d.drive()
            d.state = json.loads(d.state_path.read_text())
            self.assertEqual(len(d.state["rounds"]), 1)
            d.run_round = lambda row: row.update(phase="completed")
            d.persist_hypothesis = Mock(side_effect=[SystemExit, {}])
            with self.assertRaises(SystemExit):
                d.drive()
            d.state = json.loads(d.state_path.read_text())
            self.assertEqual(d.state["pending_hypothesis"]["option_id"], self.b["id"])
            d.drive()
        self.assertEqual(d.plan.call_count, 2)
        self.assertEqual(d.state["next_hypothesis"]["option_id"], self.b["id"])
        self.assertEqual(d.state["status"], "completed")

    def test_planner_fallback_does_not_hide_bad_evidence(self):
        d = self.driver(planner_failure="reference")
        with patch("agent.research.outage_study.load_simulation_result", side_effect=ModelError("bad evidence")):
            with self.assertRaisesRegex(ModelError, "bad evidence"):
                d.plan()

    def test_geometry_and_orientation(self):
        from agent.research.building_summary import describe_solver
        vertices = [dict(vertex_x_coordinate=x, vertex_y_coordinate=0, vertex_z_coordinate=z)
                    for x, z in [(0,0),(3,0),(3,2),(0,2)]]
        data = {"Building": {"dorm": {"north_axis": 10}}, "GlobalGeometryRules": {"rules": {}},
                "BuildingSurface:Detailed": {"face": dict(zone_name="Z", outside_boundary_condition="Outdoors",
                    surface_type="Wall", construction_name="C", vertices=vertices)},
                "Construction": {"C": {"outside_layer": "paint"}}, "Zone": {"Z": {"direction_of_relative_north": 20}}}
        row = describe_solver(data, ["Z"])["evaluation"]["Z"]["outdoors"][0]
        self.assertEqual((row["gross_m2"], row["azimuth_deg"]), (6, 210))

    def test_search_confirms_best_feasible_pair_with_ablations(self):
        from agent.research import physics_matrix as pm
        screen, full = self.root/"screen.json", self.root/"full.json"
        save_json(screen, {"analyses": {"SET": {"ranking": [["a","b"], ["c","b"], ["c"]]}},
                           "rows": [{"options":["a","b"],"air":{"feasible":False}},
                                    {"options":["c","b"],"air":{"feasible":True}}, {"options":["c"]}]})
        with patch.object(pm, "matrix", side_effect=[screen, full]) as compute, \
             patch.object(pm, "confirmation", return_value={}) as confirm:
            chosen = pm.search("test", ["a","b","c"])
        self.assertEqual(chosen["pair"], ["c","b"])
        self.assertEqual([c.kwargs["minutes"] for c in compute.call_args_list], [10,1])
        self.assertEqual(compute.call_args.args[1], ["c","b"])
        confirm.assert_called_once_with(screen, full)

    def test_matrix_recovery_keeps_ids_and_rejects_stale_stop(self):
        from agent.research import matrix_job as job
        folder = self.root / ".studies/pilot"
        folder.mkdir(parents=True)
        ids = [self.a["id"],"roof"]
        save_json(folder/"contract.json",dict(case=self.case,candidates=[self.a,{"id":"roof","type":"roof_insulation"}]))
        save_json(folder/"state.json",dict(status="completed",baseline_status="ready"))
        old = dict(ids=ids, job_id="old",status="cancelled")
        with patch.object(job,"launch_worker") as launch, patch.object(job,"wait_for_worker"), \
             patch.object(job,"current_job",return_value=old), patch.object(job,"resolve_openstudio"):
            for payload in ({"ids":ids[:1]}, {"ids":ids+ids}, {"resume":"different"}, {"ids":["missing","roof"]}):
                with self.assertRaises(ModelError):
                    job.submit("pilot",payload)
            with self.assertRaises(ModelError):
                job.stop("pilot","old")
            job.submit("pilot",{"resume":"old"})
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[1]["ids"],ids)
            self.assertEqual(launch.call_args.args[1]["resumed_from"],"old")
            with job.candidate_lock(folder):
                with self.assertRaises(BlockingIOError):
                    job.submit("pilot",{"ids":ids})

    def test_matrix_cancel_during_submission(self):
        from agent.research import matrix_job as job
        from agent.research.physics_matrix import check_stop
        from agent.energyplus.simulation import RunCancelled
        root = job.job_folder("pilot","cancelled")
        root.mkdir(parents=True)
        save_json(root/"result.json",dict(ids=[],criterion="SET"))
        (root/"stop").touch()
        with self.assertRaises(RunCancelled):
            check_stop(root/"stop")
        job.work("pilot","cancelled")
        self.assertEqual(json.loads((root/"result.json").read_text())["status"], "cancelled")
