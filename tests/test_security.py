import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ferry_common as fc  # noqa: E402


class TicketKeyTest(unittest.TestCase):
    def test_rejects_keys_that_could_leave_the_state_dir(self):
        cfg = {"state_dir": "/tmp/x"}
        for bad in ("../etc", "a/b", "..", "", "A-1/../../x", "-rf"):
            with self.assertRaises(ValueError, msg=bad):
                fc.ticket_dir(cfg, bad)
        self.assertEqual(fc.ticket_dir(cfg, "ACME-12"), Path("/tmp/x/tickets/ACME-12"))


class PrivateFilesTest(unittest.TestCase):
    def test_state_dir_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state"
            target.mkdir(mode=0o755)
            fc.ensure_private_dir(target)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)

    def test_config_file_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            _os.environ["FERRY_CONFIG"] = str(Path(tmp) / "ferry.json")
            try:
                path = fc.update_config_file(lambda d: d.update(a=1))
            finally:
                del _os.environ["FERRY_CONFIG"]
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class BrokenPatternTest(unittest.TestCase):
    def test_a_broken_regex_in_the_config_does_not_crash(self):
        cfg = {"tracker": {}, "sources": [{"site": "https://a.example.com", "cloud_id": "c", "ticket_pattern": "([unclosed"}],
               "ticket_pattern": r"^A-\d+$"}
        self.assertTrue(fc.is_ticket("A-1", cfg))
        self.assertFalse(fc.is_ticket("B-1", cfg))
        self.assertEqual(fc.source_for(cfg, "B-1")["site"], "https://a.example.com")


class CloudIdTest(unittest.TestCase):
    def test_redirect_to_another_host_is_refused(self):
        import urllib.error
        import urllib.request
        handler_cls = {}

        def fake_build(*handlers):
            handler_cls["h"] = handlers[0]()

            class Op:
                def open(self, url, timeout=0):
                    h = handler_cls["h"]
                    h.redirect_request(urllib.request.Request(url), None, 302, "", {}, "https://evil.example.com/x")
            return Op()
        with mock.patch.object(urllib.request, "build_opener", fake_build):
            self.assertEqual(fc.resolve_cloud_id("https://acme.atlassian.net"), "")

    def test_rejects_non_site_input(self):
        for bad in ("", "localhost", "http://10.0.0.1", "javascript:alert(1)", "file:///etc/passwd"):
            self.assertEqual(fc.normalize_site(bad) if bad not in ("http://10.0.0.1",) else fc.normalize_site(bad), "", bad)




class EnvScrubTest(unittest.TestCase):
    def test_scrub_env_drops_credentials_and_keeps_the_rest(self):
        env = {"PATH": "/usr/bin", "HOME": "/home/x", "GH_TOKEN": "a", "GITHUB_TOKEN": "b", "SSH_AUTH_SOCK": "/s",
               "DBUS_SESSION_BUS_ADDRESS": "u", "AWS_SECRET_ACCESS_KEY": "k", "MY_API_KEY": "k",
               "ANTHROPIC_API_KEY": "k", "DB_PASSWORD": "p", "LANG": "C", "DOCKER_HOST": "unix:///x"}
        out = fc.scrub_env(env)
        self.assertEqual(set(out), {"PATH", "HOME", "LANG", "DOCKER_HOST"})


if __name__ == "__main__":
    unittest.main()
