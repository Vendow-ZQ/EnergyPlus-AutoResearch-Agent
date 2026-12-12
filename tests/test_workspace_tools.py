import fcntl
import json
import subprocess
from hashlib import sha256
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent.tools.registry import execute_tool, reusable_call_key


class WorkspaceToolsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))
        self.enterContext(patch("agent.energyplus.catalog.MODEL_ROOT", self.root / "models"))
        self.baseline = self.root / "models/building/v1"
        self.baseline.mkdir(parents=True)
        self.workflow = {
            "seed_file": "seed.osm", "weather_file": "weather.epw", "run_directory": "run", "steps": [],
        }
        (self.baseline / "manifest.json").write_text('{"entry":"model.osw"}')
        (self.baseline / "model.osw").write_text(json.dumps(self.workflow))
        (self.baseline / "seed.osm").write_text("OSM model\nThickness, 0.03\n")
        (self.baseline / "weather.epw").write_text("Weather fixture\n")

    def call(self, tool_name, **kwargs):
        return execute_tool(tool_name, json.dumps(kwargs))

    def candidate(self):
        result = self.call("create_model_candidate", model_id="building", revision="v1", candidate_id="trial")
        self.assertEqual(result["status"], "created")
        return result

    def test_file_tools_preserve_baseline_and_check_exact_match(self):
        original = "Thickness, 0.03"
        changed = "Thickness, 0.06"
        baseline = "models/building/v1/seed.osm"
        self.assertIn("error", self.call("edit_file", path=baseline, old_text=original, new_text=changed))
        target = self.candidate()["model_directory"] + "/seed.osm"
        page = self.call("read_file", path=target, max_lines=1)
        self.assertEqual(page["text"], "1: OSM model")
        self.assertEqual(page["next_line"], 2)
        edit = self.call("edit_file", path=target, old_text=original, new_text=changed)
        self.assertEqual(edit["line"], 2)
        self.assertNotEqual(edit["before_sha256"], edit["after_sha256"])
        self.assertIn("error", self.call("edit_file", path=target, old_text=original, new_text=changed))
        self.assertIn(changed, self.call("read_file", path=target, start_line=2)["text"])
        self.assertIn(original, self.call("read_file", path=baseline)["text"])

    def test_raw_reader_resumes_a_long_utf8_line_and_preserves_the_file_hash(self):
        path = "models/building/v1/seed.osm"
        original = "窗" * 12 + "\r\nnext\r\n"
        (self.root / path).write_bytes(original.encode("utf-8"))
        pages = []
        with patch("agent.tools.read_file.MAX_TOOL_OUTPUT", 13):
            page = self.call("read_file", path=path, format="raw")
            self.assertEqual((page["next_line"], page["next_column"]), (1, 5))
            for _ in range(5):
                self.assertEqual(page["sha256"], sha256(original.encode("utf-8")).hexdigest())
                self.assertLessEqual(len(page["text"].encode("utf-8")), 13)
                pages.append(page["text"])
                if page["next_line"] is None:
                    break
                page = self.call("read_file", path=path, format="raw", start_line=page["next_line"],
                                 start_column=page["next_column"])
        self.assertEqual("".join(pages), original)

    def test_batch_edits_preview_and_commit_against_the_same_original(self):
        (self.baseline / "seed.osm").write_bytes(b"A=1\r\nB=2\r\nC=3\r\n")
        path = self.candidate()["model_directory"] + "/seed.osm"
        file = self.root / path
        original = file.read_bytes()
        digest = self.call("read_file", path=path, format="raw")["sha256"]
        batch = [{"old_text": "A=1\nB=2", "new_text": "A=10\nB=20"}, {"old_text": "C=3", "new_text": "C=30"}]
        preview = self.call("edit_file", path=path, edits=batch, expected_sha256=digest, dry_run=True)
        self.assertEqual(preview["status"], "preview")
        self.assertEqual([change["line"] for change in preview["changes"]], [1, 3])
        self.assertEqual(file.read_bytes(), original)

        for wrong in (
            [batch[0], {"old_text": "missing", "new_text": "replace"}],
            [batch[0], {"old_text": "B=2", "new_text": "B=22"}],
            [batch[0], {"old_text": "C=3"}],
        ):
            self.assertIn("error", self.call("edit_file", path=path, edits=wrong))
            self.assertEqual(file.read_bytes(), original)
        committed = self.call("edit_file", path=path, edits=batch, expected_sha256=digest)
        self.assertEqual(committed["after_sha256"], preview["after_sha256"])
        self.assertEqual(file.read_bytes(), b"A=10\r\nB=20\r\nC=30\r\n")
        stale = self.call("edit_file", path=path, old_text="C=30", new_text="C=31", expected_sha256=digest)
        self.assertIn("changed since it was read", stale["error"])

    def test_edit_rejects_even_overlapping_occurrences_of_one_search_text(self):
        (self.baseline / "seed.osm").write_text("aaa\n")
        path = self.candidate()["model_directory"] + "/seed.osm"
        outcome = self.call("edit_file", path=path, old_text="aa", new_text="b")
        self.assertIn("ambiguous", outcome["error"])
        self.assertEqual((self.root / path).read_text(), "aaa\n")

    def test_terminal_and_files_reject_escape_and_unlisted_commands(self):
        (self.root / ".env").write_text("outside scope\n")
        (self.baseline / "escape.txt").symlink_to(self.root / ".env")
        for path in ("models/building/v1/escape.txt", "models/../.env", str(self.root / ".env")):
            self.assertIn("error", self.call("read_file", path=path))
            self.assertIn("error", self.call("run_terminal", command="rg", path=path, search="outside"))
        self.assertIn("error", self.call("run_terminal", command="sh", path="models"))
        self.assertIn("model.osw", self.call("run_terminal", command="ls", path="models/building/v1")["output"])
        self.assertIn("error", self.call("create_model_candidate", model_id="building", candidate_id="trial"))
        self.assertFalse((self.root / "workbench/trial").exists())

    def test_text_search_finds_exact_line_with_context_without_rg(self):
        with patch("agent.tools.run_terminal.subprocess.run", side_effect=FileNotFoundError("rg")) as shell:
            path = "models/building/v1/seed.osm"
            match = self.call("run_terminal", command="rg", path=path, search="Thickness, 0.03", context_lines=1)
            self.assertEqual(match["match_lines"], [2])
            self.assertEqual(match["output"], "1:OSM model\n2:Thickness, 0.03")
            self.assertEqual(self.call("run_terminal", command="rg", path=path, search="missing")["exit_code"], 1)
            shell.assert_not_called()

    def test_text_search_reports_match_column_and_next_page(self):
        (self.baseline / "seed.osm").write_text("窗" * 1000 + " target\nignored\nother target")
        args = {"command": "rg", "path": "models/building/v1/seed.osm", "search": "target", "max_matches": 1}
        page = self.call("run_terminal", **args)
        self.assertEqual(page["matches"], [{"line": 1, "column": 1002}])
        self.assertTrue(page["lines_truncated"])
        tail = self.call("run_terminal", **args, start_line=page["next_line"])
        self.assertEqual(tail["output"], "3:other target")
        self.assertIsNone(tail["next_line"])

    def test_object_queries_read_current_candidate_input(self):
        (self.baseline / "manifest.json").write_text('{"entry":"model.epJSON"}')
        (self.baseline / "model.epJSON").write_text('{"Zone":{"Dorm":{"multiplier":1}}}')
        candidate = self.candidate()
        args = {"candidate_id": "trial", "object_type": "Zone", "name": "Dorm", "field_names": ["multiplier"]}
        self.assertIsNone(reusable_call_key("query_model_objects", json.dumps(args)))
        with patch("agent.energyplus.native.energyplus_executable", return_value=None):
            first = self.call("query_model_objects", **args)
            self.assertEqual(first["source"]["workspace_path"], candidate["entry"])
            self.assertEqual(first["objects"][0]["fields"][0]["value"], 1)
            self.assertEqual(self.call("edit_file", path=candidate["entry"], old_text='"multiplier":1',
                                       new_text='"multiplier":2')["status"], "edited")
            self.assertEqual(self.call("query_model_objects", **args)["objects"][0]["fields"][0]["value"], 2)
        self.assertIn("error", self.call("query_model_objects", **args, view="solver"))
        self.assertIn("error", self.call("query_model_objects", **args, model_id="building"))

    def test_openstudio_translates_a_snapshot_and_preserves_run_ids(self):
        candidate = self.candidate()
        target = candidate["model_directory"] + "/seed.osm"
        self.call("edit_file", path=target, old_text="0.03", new_text="0.06")

        def launch(command, workflow, log, timeout):
            self.assertIn("--measures_only", command)
            data = json.loads(workflow.read_text())
            seed = Path(data["seed_file"])
            self.assertIn("0.06", seed.read_text())
            self.assertTrue(seed.is_relative_to(workflow.parent))
            output = Path(data["run_directory"])
            output.mkdir()
            (output / "in.idf").write_text("Material, Thickness, 0.06;\n")
            log.write_text("translating\n")
            return 0

        with (
            patch("agent.energyplus.simulation.resolve_openstudio", return_value=Path("/mock/openstudio")),
            patch("agent.energyplus.simulation.read_input", return_value={"objects": []}),
            patch("agent.energyplus.simulation.launch_openstudio", side_effect=launch) as launcher,
        ):
            result = self.call("run_openstudio", action="translate", candidate_id="trial", run_id="verify")
            self.assertEqual(result["status"], "translated")
            self.assertEqual(result, self.call("run_openstudio", action="translate", candidate_id="trial", run_id="verify"))
            self.assertEqual(result, self.call("run_openstudio", action="status", candidate_id="trial", run_id="verify"))
            self.assertIn("error", self.call("run_openstudio", action="run", candidate_id="trial", run_id="verify"))
            launcher.assert_called_once()

        self.assertIn("0.06", self.call("read_file", path=result["files"]["in.idf"])["text"])
        with patch("agent.energyplus.inspection.read_input", return_value={"objects": [], "version": "25.2"}) as read:
            solver = self.call("query_model_objects", candidate_id="trial", view="solver", run_id="verify")
            self.assertEqual(solver["source"]["workspace_path"], result["files"]["in.idf"])
            read.assert_called_once_with(self.root / result["files"]["in.idf"])
        self.assertIn("0.03", (self.baseline / "seed.osm").read_text())
        self.assertEqual(json.loads((self.root / candidate["entry"]).read_text()), self.workflow)

    def test_openstudio_preserves_timeout_status_and_rejects_unregistered_measures(self):
        candidate = self.candidate()
        with (
            patch("agent.energyplus.simulation.resolve_openstudio", return_value=Path("/mock/openstudio")),
            patch("agent.energyplus.simulation.read_input", return_value={"objects": []}),
            patch("agent.energyplus.simulation.launch_openstudio", side_effect=subprocess.TimeoutExpired("openstudio", 1)) as launcher,
        ):
            result = self.call("run_openstudio", action="run", candidate_id="trial", run_id="expired", timeout_seconds=1)
            self.assertEqual(result["status"], "timed_out")
            self.assertEqual(result, self.call("run_openstudio", action="status", candidate_id="trial", run_id="expired"))
            self.call("edit_file", path=candidate["entry"], old_text='"steps": []',
                      new_text='"steps": [{"measure_dir_name": "unregistered"}]')
            rejected = self.call("run_openstudio", action="run", candidate_id="trial", run_id="unsafe")
            self.assertEqual(rejected["status"], "failed")
            self.assertIn("measure sequence", rejected["error"])
            launcher.assert_called_once()

    def test_background_status_detects_a_worker_that_exited_without_a_result(self):
        self.candidate()
        run = self.root / "workbench/trial/runs/test"
        run.mkdir(parents=True)
        record = {"status": "running", "action": "run", "background": True}
        (run / "result.json").write_text(json.dumps(record))
        with (run / ".worker.lock").open("wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.call("run_openstudio", action="status", candidate_id="trial", run_id="test"), record)
        result = self.call("run_openstudio", action="status", candidate_id="trial", run_id="test")
        self.assertEqual(result["status"], "interrupted")
        self.assertIn("without a final status", result["error"])

    def test_background_worker_saves_a_workflow_preflight_failure(self):
        (self.baseline / "manifest.json").write_text('{"entry":"design.epJSON"}')
        (self.baseline / "design.epJSON").write_text('{"Zone": {"Dorm": {}}}')
        self.candidate()
        with patch("agent.energyplus.simulation.resolve_openstudio", return_value=Path("/mock/openstudio")):
            result = self.call("run_openstudio", action="translate", candidate_id="trial", run_id="unsupported",
                               wait_seconds=5)
        self.assertTrue(result["background"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("requires a registered OSW", result["error"])
        self.assertEqual(self.call("run_openstudio", action="status", candidate_id="trial", run_id="unsupported"), result)

    def test_window_edit_rejects_invalid_properties_before_running_openstudio(self):
        self.candidate()
        args = {"candidate_id": "trial", "window_name": "Dorm Window", "shgc": 0.35}
        with patch("agent.energyplus.openstudio_edit.subprocess.run") as command:
            for value in (-1, True, float("nan")):
                with self.subTest(u_factor=value):
                    self.assertIn("error", self.call("set_window_glazing", **args, u_factor=value))
            command.assert_not_called()
