"""Retrospective evidence cannot silently become planning input."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from agent.research.batch_audit import date_series_digest
from agent.research.notebook import date_checks, notebook
from agent.research.evidence import ledger, synthesize
from agent.research.store import save_json
from agent.ui.web import workbench_projection, batches


class ContextTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("agent.workspace.AGENT_ROOT", self.root))

    def test_ineligible_studies_are_not_read_as_evidence(self):
        for key in ("hidden", "masked", "running", "annual"):
            folder = self.root / ".studies" / key
            folder.mkdir(parents=True)
            save_json(folder/"state.json", {"study_id":key, "status":"running" if key=="running" else "completed"})
            save_json(folder/"contract.json", {"case":{"feedback":key, "annual":key=="annual"}})
        (self.root/".studies/hidden/.deleted").touch()
        with patch("agent.research.evidence.audit_batch") as audit:
            data = ledger()
            audit.assert_not_called()
        self.assertEqual(data["groups"], [])
        self.assertEqual({r["batch"] for r in data["skipped"]}, {"running","masked","annual"})

    def test_group_disagreement_blocks_bracket(self):
        candidates = [dict(id=str(i), type="window", target={"object_id":"all"},
                           parameter=dict(name="shgc",value=i/10,unit="1")) for i in (2,3,4)]
        rows = [dict(id="2",delta=2),dict(id="4",delta=-1)]
        def report():
            return synthesize(dict(candidates=candidates,observations=rows))
        self.assertEqual(report()["series"][0]["brackets"], [[.2,.4]])
        rows.append(dict(id="2",delta=-1))
        self.assertEqual(report()["series"][0]["brackets"], [])
        self.assertEqual(report()["tested"], 2)
        self.assertEqual([x["id"] for x in report()["next"]], ["3"])

    def test_list_refreshes_on_atomic_save_and_delete(self):
        folder = self.root / ".studies" / "sample"
        folder.mkdir(parents=True)
        for status in ("ready","completed"):
            save_json(folder/"state.json",dict(study_id="sample",status=status))
            self.assertEqual(batches()[0]["status"],status)
        (folder/".deleted").touch()
        self.assertEqual(batches(),[])

    def test_workbench_does_not_mutate_evidence(self):
        full = dict(contract=dict(measure_scope="whole_building", candidates=[
            dict(id="one",target=dict(count=2,members=["A","B"]))]),state={"rounds":[]})
        compact = workbench_projection(full)
        self.assertEqual(compact["contract"]["candidates"][0]["target"], {"count":2})
        self.assertEqual(full["contract"]["candidates"][0]["target"]["members"], ["A","B"])

    def test_dates_only_link_exact_settings_once_per_date(self):
        def trial(date, gain, *, zone="Z", setting="a", interval=10):
            contract = dict(case=dict(resilience_index="SET", outage_date=date, zones=[zone]))
            baseline = dict(conditions=dict(outage_date=date, solver="same"),
                            method=dict(interval_minutes=interval))
            point = dict(id="test", setting_key=setting, low=gain, high=gain, median_delta=gain)
            return dict(case=contract["case"], date_series=date_series_digest(contract, baseline),
                        observations=[dict(batch=date, round=1, id="test")], series=[dict(points=[point])])
        trials = [trial("08-09", 2), trial("08-09", 2), trial("08-16", -1),
                  trial("08-23", 3), trial("08-23", 4), trial("08-30", 1, zone="Y"),
                  trial("08-30", 1, setting="b"), trial("08-30", 1, interval=1)]
        date_checks(trials)
        for i, trial in enumerate(trials):
            dates = trial["series"][0]["points"][0].get("dates", [])
            self.assertEqual([d["delta"] for d in dates], [2, -1] if i < 3 else [])

    def test_notes_require_audited_sources_and_campaigns_follow_anchors(self):
        def group(key):
            return dict(key=key, batches=[dict(id=key, archives=["ok"])])
        data = dict(groups=[group("a"), group("b")])
        notes = dict(memories=[], groups=[dict(key="a", batches=["a"], notes="verified"),
                                         dict(key="b", batches=["b","missing"], notes="stale")])
        panel = dict(events=[dict(batch="a"),dict(batch="c")])
        with patch("agent.research.notebook.ledger", return_value=data), \
             patch("agent.research.notebook.memory_view", return_value=notes), \
             patch("agent.research.notebook.replications", return_value=dict(campaigns=[panel], excluded=[])):
            first, second = notebook()["groups"]
        self.assertEqual(first["notes"], "verified")
        self.assertEqual(first["campaigns"], [panel])
        self.assertNotIn("notes", second)
        self.assertEqual(second["campaigns"], [])
