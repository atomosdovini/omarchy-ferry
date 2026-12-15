import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import tempfile
import unittest
from pathlib import Path

from test_ferry_gate import ROOT, load_ferry


class Events:
    def __init__(self):
        self.events = []

    def event(self, msg):
        self.events.append(msg)


class PublicTextTest(unittest.TestCase):
    """Commit messages, PR titles and PR bodies must not show that the ferry pipeline exists."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        data = json.loads((ROOT / "examples" / "generic.json").read_text())
        data["state_dir"] = str(d / "state")
        (d / "ferry.json").write_text(json.dumps(data))
        self.ferry = load_ferry(d / "ferry.json")
        self.t = Events()

    def tearDown(self):
        self.tmp.cleanup()

    def test_unwraps_ferry_run_run(self):
        text = "- ferry-run run 'BUNDLE_GEMFILE=Gemfile.next bundle exec rspec spec/requests': 35 examples"
        self.assertEqual(self.ferry.public_text(self.t, text),
                         "- BUNDLE_GEMFILE=Gemfile.next bundle exec rspec spec/requests: 35 examples")

    def test_unwraps_named_commands(self):
        text = "- `ferry-run rspec spec/models/trade_spec.rb`: passed\n- ferry-run lint: no offenses"
        self.assertEqual(self.ferry.public_text(self.t, text),
                         "- `rspec spec/models/trade_spec.rb`: passed\n- lint: no offenses")
        self.assertEqual(self.t.events, [])

    def test_drops_lines_that_still_mention_ferry_and_logs_them(self):
        text = "## Notes\n- Prepared by ferry.\n- Real note."
        self.assertEqual(self.ferry.public_text(self.t, text), "## Notes\n- Real note.")
        self.assertEqual(len(self.t.events), 1)

    def test_leaves_clean_text_alone(self):
        text = "TV-1: Bump rack\n\nWhy it changed."
        self.assertEqual(self.ferry.public_text(self.t, text), text)


if __name__ == "__main__":
    unittest.main()
