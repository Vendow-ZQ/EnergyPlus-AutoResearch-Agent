"""Web boundaries and ledger feedback, with the physics call replaced."""
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from agent import workspace
from agent.energyplus.catalog import read_json
from agent.research import physics_matrix, research_job
from agent.research.store import save_json, study_path
from agent.ui.web import WorkbenchHandler


class ResearchWebTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(workspace, "AGENT_ROOT", self.root))
        self.source = study_path("demo")
        self.source.mkdir(parents=True)
        self.state = dict(kind="outage", status="ready", baseline_status="ready", rounds=[])
        self.options = {i: dict(id=i, type=factor, target=dict(scope="whole_building"))
                        for i, factor in [("g", "window_glazing"), ("r", "roof_insulation")]}
        self.contract = dict(case=dict(resilience_index="SET", zones=["room"]), score_method={},
                             measure_scope="whole_building", candidates=list(self.options.values()))
        save_json(self.source / "state.json", self.state)
        save_json(self.source / "contract.json", self.contract)
        self.payload = dict(glass="g", roof="r", minutes=10, workers=2, hypothesis="Test interaction")
        idf = self.source / "base.idf"
        idf.write_text("demo")
        native = (self.source, self.contract, Mock(audit={"interval_minutes": 1}), None, idf, None, None, self.options)
        self.enterContext(patch.object(physics_matrix, "native_context", return_value=native))
        self.enterContext(patch.object(physics_matrix, "prepare_solver", return_value=self.solve))
        self.enterContext(patch.object(research_job, "resolve_openstudio", return_value=Path("mock")))
        self.enterContext(patch.object(research_job, "wait_for_worker"))
        self.launch = self.enterContext(patch.object(research_job, "launch_worker", side_effect=self.queue))
        self.fail = False

    def queue(self, folder, result, module, args, executable, extra_fds):
        self.assertEqual(args, ["demo", folder.name])
        self.assertEqual(module, "agent.research.research_job")
        self.assertTrue(extra_fds)
        save_json(folder / "result.json", dict(result, status="queued"))

    def solve(self, choices):
        ids = [o["id"] for o in choices]
        if self.fail and ids == ["r"]:
            raise ValueError("No output")
        return dict(options=ids, cache_hit=False, audit=dict(interval_minutes=10),
                    inputs={"in.idf": "test"}, outputs={"in.idf": "test"}, scores=dict(SET=[60, 62, 67][len(ids)]))

    def request(self, payload=None, query=""):
        handler = Mock(path="/api/batches/demo/research" + query)
        handler.allowed_host.return_value = True
        if payload is None:
            WorkbenchHandler.do_GET(handler)
        else:
            body = json.dumps(payload).encode()
            handler.headers = Message()
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Content-Length"] = str(len(body))
            handler.rfile = BytesIO(body)
            WorkbenchHandler.do_POST(handler)
        return handler.reply.call_args.args

    def run_plan(self):
        code, submitted = self.request(self.payload)
        self.assertEqual(code, 202)
        session = submitted["session"]
        research_job.work("demo", session)
        self.assertEqual(read_json(self.source / "state.json"), self.state)
        return session

    def test_http_round_and_failed_row(self):
        complete = self.run_plan()
        self.fail = True
        failed = self.run_plan()
        code, data = self.request(query="?session=" + complete)
        self.assertEqual(code, 200)
        self.assertEqual(len(data["sessions"]), 2)
        self.assertEqual(data["current"]["id"], complete)
        row, = data["rounds"]
        self.assertEqual([task["options"] for task in row["tasks"]], [(), ("g",), ("r",), ("g","r")])
        self.assertEqual(row["interaction"], 3)
        _, data = self.request(query="?session=" + failed)
        self.assertEqual(data["current"]["status"], "failed")
        row, = data["rounds"]
        self.assertTrue(row["settled"])
        self.assertIsNone(row["interaction"])
        self.assertIsNone(row["tasks"][2]["set_score"])

    def test_invalid_contract_options_or_busy_batch_never_launch(self):
        for change in [dict(workers=True), dict(minutes=2), dict(roof="g"), dict(glass=None),
                       dict(hypothesis="  "), dict(budget=3), dict(workers=5)]:
            self.assertEqual(self.request(dict(self.payload, **change))[0], 400)
        with workspace.candidate_lock(self.source):
            self.assertEqual(self.request(self.payload)[0], 409)
        for change in [dict(resilience_index="HI"), dict(feedback="masked"), dict(zones=[]), dict(annual={"a": 1})]:
            save_json(self.source / "contract.json", dict(self.contract, case=dict(self.contract["case"], **change)))
            self.assertEqual(self.request(self.payload)[0], 400)
        self.launch.assert_not_called()

    def test_cancel_before_dispatch_and_protect_foreign_sessions(self):
        _, submitted = self.request(self.payload)
        session = submitted["session"]
        self.assertEqual(self.request(dict(stop="../demo"))[0], 400)
        self.assertEqual(self.request(dict(stop=session))[0], 202)
        research_job.work("demo", session)
        _, data = self.request()
        self.assertEqual(data["current"]["status"], "cancelled")
        self.assertFalse(data["rounds"])
        self.assertEqual(self.request(dict(stop=session))[0], 400)
        (self.source / ".deleted").touch()
        self.assertEqual(self.request()[0], 404)

    def test_python_session_and_inconsistent_evidence(self):
        session = self.run_plan()
        job = research_job.root("demo") / session
        (job / "result.json").rename(job / "saved.json")
        _, data = self.request()
        self.assertFalse(data["current"]["web"])
        self.assertEqual(data["current"]["status"], "settled")
        record = job / "ledger/round-1/r1-1.json"
        save_json(record, dict(read_json(record), set_score=17))
        _, data = self.request()
        self.assertIn("error", data)
        self.assertFalse(data["rounds"])
