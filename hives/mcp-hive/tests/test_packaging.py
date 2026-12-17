"""mcp-hive's packaging record (#463) and the native install it leaves alone.

Offline: no server is started and nothing is fetched. Run from the repo root:
  python3 -B -m unittest discover -s hives/mcp-hive/tests
"""
import datetime
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
SERVERS = HIVE / "servers"
RECORD = json.loads((HIVE / "packaging.json").read_text())
EXPANDED = {"PLUGIN_ROOT", "PLUGIN_DATA"}  # all Agent Plugins 1.0.0 expands
PLACEHOLDER = re.compile(r"\$\{([^}]+)\}")


def specs():
    return {d.name: json.loads((d / "mcp.json").read_text())
            for d in sorted(SERVERS.iterdir()) if (d / "mcp.json").is_file()}


class PackagingRecord(unittest.TestCase):
    def test_every_record_is_complete_and_names_a_local_server(self):
        servers = specs()
        for name, r in RECORD["servers"].items():
            with self.subTest(server=name):
                self.assertIn(name, servers, "no such server in servers/")
                self.assertIn("config", servers[name], "only a local server needs a packaging record")
                self.assertIsInstance(r["carries"], bool)
                self.assertTrue(r["reason"].strip())
                self.assertTrue(r["quotes"], "a reason is backed by quotes from its sources")
                self.assertTrue(r["sources"] and all(s.startswith("https://") for s in r["sources"]))
                datetime.date.fromisoformat(r["checked"])

    def test_a_server_needing_an_unexpanded_placeholder_has_a_record(self):
        for name, spec in specs().items():
            c = spec.get("config", {})
            used = {v for s in list(c.get("args", [])) + list(c.get("env", {}).values())
                    for v in PLACEHOLDER.findall(s)}
            if used - EXPANDED:
                with self.subTest(server=name):
                    self.assertIn(name, RECORD["servers"],
                                  f"{name} needs {sorted(used - EXPANDED)}; say in packaging.json how it packages")

    def test_filesystem_and_git_are_recorded_as_not_carried(self):
        self.assertEqual({n for n, r in RECORD["servers"].items() if not r["carries"]}, {"filesystem", "git"})


class NativeInstall(unittest.TestCase):
    def test_the_installer_still_fills_in_the_workspace(self):
        project = Path(tempfile.mkdtemp(prefix="mcp hive "))  # a space, as a real path may have
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        out = subprocess.run([sys.executable, "-B", str(HIVE / "scripts" / "install.py"), "--dry-run",
                              "--harness", "claude-code", "--server", "filesystem", "--server", "git",
                              "--dir", str(project)], capture_output=True, text=True, check=True).stdout
        written = json.loads(out.split(":\n", 1)[1].rsplit("\ndone.", 1)[0])["mcpServers"]
        self.assertEqual(written["filesystem"]["args"][-1], str(project.absolute()))
        self.assertEqual(written["git"]["args"], ["mcp-server-git", "--repository", str(project.absolute())])
        self.assertNotIn("${WORKSPACE}", out)
        self.assertEqual(list(project.iterdir()), [], "a dry run writes nothing")


if __name__ == "__main__":
    unittest.main()
