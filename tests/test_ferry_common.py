import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ferry_common as fc  # noqa: E402


class ConfigTest(unittest.TestCase):
    def test_defaults_are_generic_and_unconfigured_without_ferry_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["FERRY_CONFIG"] = str(Path(tmp) / "missing.json")
            try:
                cfg = fc.load_config()
            finally:
                del os.environ["FERRY_CONFIG"]
        self.assertEqual(cfg["project"]["repo_id"], "main")
        self.assertFalse(cfg["_configured"])

    def test_config_path_prefers_env_then_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["FERRY_CONFIG"] = str(Path(tmp) / "x.json")
            try:
                self.assertEqual(fc.config_path(), Path(tmp) / "x.json")
            finally:
                del os.environ["FERRY_CONFIG"]

    def test_ferry_json_layers_over_generic_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ferry.json"
            path.write_text(json.dumps({"project": {"name": "acme"}, "default_base": "develop"}))
            os.environ["FERRY_CONFIG"] = str(path)
            try:
                cfg = fc.load_config()
            finally:
                del os.environ["FERRY_CONFIG"]
        self.assertEqual(cfg["project"]["name"], "acme")
        self.assertEqual(cfg["project"]["conventions_file"], "CLAUDE.md")  # from generic defaults
        self.assertEqual(cfg["default_base"], "develop")
        self.assertEqual(cfg["runner"]["type"], "local")

    def test_example_profiles_are_valid(self):
        for name in ("generic", "docker-staging"):
            data = json.loads((fc.EXAMPLES / f"{name}.json").read_text())
            for key in ("lint", "test"):
                if data["gate"].get(key):
                    self.assertIn(data["gate"][key], data["commands"], f"{name}: gate.{key}")


if __name__ == "__main__":
    unittest.main()
