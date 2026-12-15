import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tui import data  # noqa: E402


def cfg_for(tmp):
    return {"state_dir": str(tmp)}


def write_state(tmp, key, **s):
    d = Path(tmp) / "tickets" / key
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(s))
    return d


class DataTest(unittest.TestCase):
    def test_progress_bar_bounds(self):
        self.assertEqual(data.progress_bar("QUEUED", 10), "░" * 10)
        self.assertEqual(data.progress_bar("READY_FOR_HUMAN", 10), "█" * 10)
        self.assertEqual(data.progress_bar("DONE", 10), "█" * 10)
        self.assertEqual(data.progress_bar("FIXING"), data.progress_bar("IMPLEMENTING"))

    def test_stalled_when_worker_dead_and_not_terminal(self):
        v = data.make_view("TV-1", {"state": "IMPLEMENTING", "worker_pid": 99999999})
        self.assertTrue(v.stalled)
        self.assertEqual(v.extra, "worker not running")

    def test_terminal_states_are_not_stalled(self):
        for st in ("NEEDS_INPUT", "FAILED", "READY_FOR_HUMAN", "PAUSED_USAGE_LIMIT"):
            self.assertFalse(data.make_view("TV-1", {"state": st}).stalled, st)

    def test_needs_input_exposes_questions_and_resume_progress(self):
        v = data.make_view("TV-1", {"state": "NEEDS_INPUT", "questions": ["a?", "b?"], "resume_state": "PLANNING",
                                    "reason": "need answers"})
        self.assertTrue(v.needs_you)
        self.assertEqual(v.questions, ["a?", "b?"])
        self.assertEqual(v.progress_state, "PLANNING")

    def test_tone_and_hint(self):
        self.assertEqual(data.make_view("T", {"state": "FAILED"}).tone, "bad")
        self.assertEqual(data.make_view("T", {"state": "READY_FOR_HUMAN"}).tone, "ok")
        stalled = data.make_view("T", {"state": "PLANNING", "worker_pid": 99999999})
        self.assertEqual((stalled.tone, stalled.hint), ("warn", "worker died: r resume"))
        self.assertIn("answer", data.make_view("T", {"state": "NEEDS_INPUT"}).hint)
        done = data.make_view("T", {"state": "DONE", "pr_number": 7})
        self.assertEqual((done.tone, done.stalled, done.needs_you), ("ok", False, False))
        self.assertIn("clean up", done.hint)
        self.assertEqual(data.STAGES[done.stage][0], "Done")
        self.assertEqual(data.STAGES[data.make_view("T", {"state": "READY_FOR_HUMAN"}).stage][0], "Ready")

    def test_stage_grouping(self):
        self.assertEqual(data.stage_index("FIXING"), data.stage_index("IMPLEMENTING"))
        self.assertEqual(data.stage_index("PR_REVIEW"), data.stage_index("PUSHING"))
        v = data.make_view("T", {"state": "NEEDS_INPUT", "resume_state": "PLANNING"})
        self.assertEqual(data.STAGES[v.stage][0], "Plan")

    def test_age(self):
        from datetime import datetime
        now = datetime(2026, 10, 2, 12, 0, 0)
        self.assertEqual(data.age("2026-10-02T11:57:00", now), "3m ago")
        self.assertEqual(data.age("2026-10-01T12:00:00", now), "1d ago")
        self.assertEqual(data.age("", now), "")

    def test_review_markdown(self):
        md = data.review_markdown(json.dumps({"verdict": "pass", "summary": "ok", "findings": [
            {"severity": "nit", "confidence": "low", "category": "style", "title": "T", "file": "a.rb", "line": 3}]}))
        self.assertIn("NIT", md)
        self.assertIn("a.rb:3", md)
        self.assertEqual(data.review_markdown("not json"), "not json")

    def test_load_tickets_skips_corrupt_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_state(tmp, "TV-2", state="QUEUED")
            write_state(tmp, "TV-1", state="FAILED", reason="boom")
            bad = Path(tmp) / "tickets" / "TV-3"
            bad.mkdir()
            (bad / "state.json").write_text("{not json")
            views = data.load_tickets(cfg_for(tmp))
            self.assertEqual([v.key for v in views], ["TV-1", "TV-2"])

    def test_load_tickets_without_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(data.load_tickets(cfg_for(Path(tmp) / "nope")), [])

    def test_logtail_incremental_and_truncate(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = write_state(tmp, "TV-1", state="QUEUED")
            log = d / "events.log"
            tail = data.LogTail(cfg_for(tmp), "TV-1", initial_lines=2)
            self.assertEqual(tail.read_new(), [])
            log.write_text("a\nb\nc\n")
            self.assertEqual(tail.read_new(), ["b", "c"])
            with open(log, "a") as fh:
                fh.write("d\n")
            self.assertEqual(tail.read_new(), ["d"])
            self.assertEqual(tail.read_new(), [])
            log.write_text("z\n")
            self.assertEqual(tail.read_new(), ["z"])


if __name__ == "__main__":
    unittest.main()
