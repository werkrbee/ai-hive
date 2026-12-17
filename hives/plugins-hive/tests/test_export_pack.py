"""Tests for exporting a pack as an Agent Plugins 1.0.0 package (scripts/export_pack.py): the
codex and grok-build profiles, valid and invalid packages, escaping paths, unsupported
components, a lost required control, and the three levels reported apart.

Offline: the schemas are pinned, sockets are refused while exporting, and every package is
written to a temporary directory. Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/plugins-hive/tests
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
HIVES = HIVE.parent
sys.path.insert(0, str(HIVE / "scripts"))
import export_pack as ex  # noqa: E402
import install_plan as ip  # noqa: E402

SKILLS = HIVES / "skills-hive" / "skills"
PLUGIN_ID = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MCP_ID = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"


def offline(fn, *a, **k):
    """Run fn with every new socket refused, so nothing is fetched or contacted."""
    with mock.patch.object(socket, "socket", side_effect=AssertionError("no network in an export")):
        return fn(*a, **k)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def pack(self, name="demo", **fields):
        d = self.tmp / "packs" / name
        d.mkdir(parents=True, exist_ok=True)
        base = {"name": name, "description": "A test pack.", "version": "1.2.0", "harnesses": ["codex", "grok-build"]}
        (d / "pack.json").write_text(json.dumps(dict(base, **fields)))
        return d / "pack.json"

    def export(self, target, out=None, hives=HIVES, targets=ex.TARGETS, **fields):
        return offline(ex.export, self.pack(**fields), target, out, hives, targets)

    def bundle(self, plugin=None, mcp=None, skills=("discover-outcomes",)):
        """A package written by hand, for the validator."""
        b = self.tmp / "bundle"
        b.mkdir()
        (b / "plugin.json").write_text(json.dumps(plugin if plugin is not None else {"$schema": PLUGIN_ID, "name": "demo"}))
        for s in skills:
            shutil.copytree(SKILLS / s, b / "skills" / s)
        if mcp is not None:
            (b / "mcp.json").write_text(json.dumps(mcp))
        return b


class Pinned(Base):
    def test_the_pinned_schemas_match_their_digests_and_the_profiles_are_valid(self):
        errs, n = ex.check()
        self.assertEqual(errs, [])
        self.assertEqual(n, 2)

    def test_a_profile_claims_support_only_with_evidence(self):
        reg = json.loads((HIVES.parent / "harnesses.json").read_text())
        good = json.loads((ex.TARGETS / "codex.json").read_text())
        self.assertEqual(ex.profile_errors("codex", good, reg), [])
        bad = json.loads(json.dumps(good))
        bad["components"]["rules"] = {"support": "portable", "evidence": "the vendor joined the standard"}
        self.assertTrue(any("standardizes only skills and mcp" in e for e in ex.profile_errors("codex", bad, reg)))
        bad = dict(good, extensions={"rules": {"namespace": "com.openai.codex", "evidence": "surely"}})
        self.assertTrue(any("needs a reverse-domain namespace, evidence and a source" in e
                            for e in ex.profile_errors("codex", bad, reg)))
        bad = dict(good, native="works in Codex")
        self.assertIn("native behavior is claimed without a recorded run", ex.profile_errors("codex", bad, reg))
        self.assertTrue(ex.profile_errors("no-such-harness", dict(good, harness="no-such-harness"), reg))

    def test_an_unknown_target_is_refused(self):
        r = self.export("gemini-cli", skills=["discover-outcomes"])
        self.assertFalse(r["qualified"])
        self.assertIn("no target profile gemini-cli.json", r["problems"][0])


class Qualified(Base):
    def test_a_skill_and_server_pack_qualifies_for_both_profiles(self):
        for target in ("codex", "grok-build"):
            out = self.tmp / f"out-{target}"
            r = self.export(target, out, skills=["discover-outcomes"], mcp=["fetch"])
            self.assertTrue(r["qualified"], ex.render(r))
            self.assertEqual(r["written"], str(out))
            plugin = json.loads((out / "plugin.json").read_text())
            self.assertEqual(plugin, {"$schema": PLUGIN_ID, "name": "demo", "version": "1.2.0",
                                      "description": "A test pack.", "license": "MIT"})
            mcp = json.loads((out / "mcp.json").read_text())
            self.assertEqual(mcp["$schema"], MCP_ID)
            self.assertEqual(mcp["mcpServers"]["fetch"]["type"], "stdio")
            self.assertTrue((out / "LICENSE").is_file())
            v = ex.validate(out)
            self.assertEqual(ex.static_errors(v), [])

    def test_the_package_is_generated_from_the_source_with_its_provenance(self):
        out = self.tmp / "out"
        self.export("codex", out, skills=["discover-outcomes"])
        source = ip.digest(SKILLS / "discover-outcomes")
        self.assertEqual(ip.digest(out / "skills" / "discover-outcomes"), source)
        prov = json.loads((out / "provenance.json").read_text())
        self.assertEqual(prov["components"][0]["digest"], source)
        self.assertEqual(prov["components"][0]["source"], "hives/skills-hive/skills/discover-outcomes")
        self.assertEqual(prov["schemas"], {n: f["sha256"] for n, f in ex.PIN["files"].items()})
        self.assertEqual(prov["agent_plugins"], "1.0.0")

    def test_knowledge_is_omitted_without_blocking(self):
        r = self.export("grok-build", skills=["discover-outcomes"], knowledge=True)
        self.assertTrue(r["qualified"], ex.render(r))
        self.assertEqual([c["category"] for c in r["components"] if c["kind"] == "knowledge"], ["optional/omitted"])

    def test_the_report_keeps_the_three_levels_apart(self):
        text = ex.render(self.export("codex", skills=["discover-outcomes"]))
        self.assertIn("Static validation (pinned schemas, the specification's rules, Agent Skills): pass", text)
        self.assertIn("Simulated loading on codex (a scripted loader; proves nothing about the client)", text)
        self.assertIn("Native behavior on codex: not verified", text)
        self.assertIn("Package format: valid.", text)
        self.assertIn("qualified on documented support; native loading not verified", text)

    def test_a_documented_client_extension_carries_in_its_namespace(self):
        targets = self.tmp / "targets"
        targets.mkdir()
        prof = json.loads((ex.TARGETS / "codex.json").read_text())
        prof["extensions"] = {"rules": {"namespace": "com.example.client", "source": "https://example.com/docs",
                                        "evidence": "a synthetic profile for this test"}}
        (targets / "codex.json").write_text(json.dumps(prof))
        out = self.tmp / "out"
        r = self.export("codex", out, targets=targets, skills=["discover-outcomes"], rules=["queen-charter"])
        self.assertTrue(r["qualified"], ex.render(r))
        self.assertEqual([c["category"] for c in r["components"] if c["kind"] == "rules"], ["supported client extension"])
        self.assertTrue((out / "com.example.client/rules/queen-charter/AGENTS.md").is_file())
        self.assertEqual(ex.static_errors(ex.validate(out)), [])

    def test_a_directory_that_isnt_empty_is_left_alone(self):
        out = self.tmp / "out"
        out.mkdir()
        (out / "mine.txt").write_text("keep\n")
        r = self.export("codex", out, skills=["discover-outcomes"])
        self.assertIsNone(r["written"])
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["mine.txt"])


class Refused(Base):
    def test_werkrbee_core_loses_a_required_control_on_both_profiles(self):
        for target in ("codex", "grok-build"):
            out = self.tmp / f"out-{target}"
            r = offline(ex.export, HIVE / "packs" / "werkrbee-core" / "pack.json", target, out)
            self.assertFalse(r["qualified"])
            self.assertFalse(out.exists(), "a refused target wrote a package")
            charter = [c for c in r["components"] if c["name"] == "queen-charter"][0]
            self.assertEqual((charter["category"], charter["control"]), ("required/unsupported", True))
            self.assertIn("a required control would be lost (ruleset queen-charter", ex.render(r))
            self.assertIn("a README note or an ignored extension isn't enforcement", ex.render(r))

    def test_a_skill_only_bundle_can_be_valid_while_the_full_pack_is_refused(self):
        self.assertTrue(self.export("codex", skills=["discover-outcomes"])["qualified"])
        r = self.export("codex", skills=["discover-outcomes"], rules=["queen-charter"])
        self.assertTrue(r["format_valid"], "the package format is fine")
        self.assertFalse(r["qualified"], "but the configuration isn't usable without the Charter")

    def test_an_agent_and_a_plan_are_controls_too(self):
        r = self.export("grok-build", skills=["discover-outcomes"], agents=["explore"], workflows=["word-count"])
        lost = {c["kind"]: c["control"] for c in r["components"] if c["category"] == "required/unsupported"}
        self.assertEqual(lost, {"agents": True, "workflows": True})

    def test_filesystem_and_git_dont_carry_and_say_why_from_mcp_hive(self):
        """#463: mcp-hive's packaging.json records why each can't name the workspace in a package."""
        for name, why in (("filesystem", "Roots, which are deprecated as of MCP 2026-07-28"),
                          ("git", "--repository is its only confinement")):
            for target in ("codex", "grok-build"):
                with self.subTest(server=name, target=target):
                    r = self.export(target, skills=["discover-outcomes"], mcp=[name])
                    server = [c for c in r["components"] if c["kind"] == "mcp"][0]
                    self.assertEqual(server["category"], "required/unsupported")
                    self.assertIn("Agent Plugins expands only ${PLUGIN_ROOT} and ${PLUGIN_DATA}", server["reason"])
                    self.assertIn(why, server["reason"])
                    self.assertIn("mcp-hive/packaging.json, checked ", server["reason"])
                    self.assertFalse(r["qualified"])

    def test_a_server_needing_a_placeholder_agent_plugins_wont_expand_doesnt_carry(self):
        """A server with no packaging record still can't rely on a placeholder the standard never expands."""
        spec = Path(tempfile.mkdtemp()) / "mcp.json"
        self.addCleanup(shutil.rmtree, spec.parent, ignore_errors=True)
        spec.write_text(json.dumps({"name": "local", "transport": "stdio",
                                    "config": {"command": "demo", "args": ["${WORKSPACE}"]}}))
        with mock.patch.object(ex.install_plan, "sources", return_value=spec):
            profile, _ = ex.load_profile("codex")
            _, problem = ex.mcp_entry("local", HIVES, profile)
        self.assertIn("${WORKSPACE}, which Agent Plugins never expands", problem)

    def test_grok_build_doesnt_expand_the_standards_plugin_variables(self):
        """Grok Build's profile lists ${PLUGIN_ROOT} and ${PLUGIN_DATA} as unexpanded (#528)."""
        spec = Path(tempfile.mkdtemp()) / "mcp.json"
        self.addCleanup(shutil.rmtree, spec.parent, ignore_errors=True)
        spec.write_text(json.dumps({"name": "local", "transport": "stdio",
                                    "config": {"command": "node", "args": ["${PLUGIN_ROOT}/server.js"]}}))
        with mock.patch.object(ex.install_plan, "sources", return_value=spec):
            for target, carries in (("codex", True), ("grok-build", False)):
                with self.subTest(target=target):
                    profile, errs = ex.load_profile(target)
                    self.assertEqual(errs, [])
                    entry, problem = ex.mcp_entry("local", HIVES, profile)
                    self.assertEqual(problem is None, carries, problem)
                    if not carries:
                        self.assertIn("${PLUGIN_ROOT}, which grok-build doesn't expand in mcp.json", problem)

    def test_a_remote_server_isnt_resolved_offline(self):
        r = self.export("codex", skills=["discover-outcomes"], mcp=["huggingface"])
        server = [c for c in r["components"] if c["kind"] == "mcp"][0]
        self.assertIn("Server Card fetched at install time", server["reason"])

    def test_dependencies_come_along_and_barrys_quoted_metadata_passes_agent_skills(self):
        r = self.export("codex", skills=["barry"])
        names = {c["name"]: c["needed_by"] for c in r["components"]}
        self.assertEqual(names, {"barry": None, "discover-outcomes": "barry"})
        self.assertEqual([s for s in r["static"] if s.startswith("skill ")], [])
        self.assertEqual(r["simulated"]["skills"], ["barry", "discover-outcomes"])
        self.assertEqual(r["simulated"]["skipped"], [])

    def test_metadata_yaml_reads_as_a_boolean_fails_agent_skills(self):
        """#462: an unquoted true is a boolean, and Agent Skills wants string metadata values."""
        hives = self.tmp / "hives"
        hives.mkdir()
        for h in HIVES.iterdir():
            if h.is_dir() and h.name != "skills-hive":
                (hives / h.name).symlink_to(h, target_is_directory=True)
        shutil.copytree(HIVES / "skills-hive", hives / "skills-hive", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(HIVES.parent / "harnesses.json", self.tmp / "harnesses.json")
        skill = hives / "skills-hive/skills/barry/SKILL.md"
        skill.write_text(skill.read_text().replace('harness-agnostic: "true"', "harness-agnostic: true", 1))
        r = self.export("codex", hives=hives, skills=["barry"])
        self.assertIn("skill barry: metadata.harness-agnostic is true, which YAML reads as a boolean; "
                      "Agent Skills wants string values", r["static"])
        self.assertEqual(r["simulated"]["skills"], ["discover-outcomes"])
        self.assertEqual(r["simulated"]["skipped"], ["barry"])

    def test_a_skill_that_links_outside_its_source_isnt_exported(self):
        hives = self.tmp / "hives"
        hives.mkdir()
        for h in HIVES.iterdir():
            if h.is_dir() and h.name != "skills-hive":
                (hives / h.name).symlink_to(h, target_is_directory=True)
        shutil.copytree(HIVES / "skills-hive", hives / "skills-hive", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(HIVES.parent / "harnesses.json", self.tmp / "harnesses.json")
        secret = self.tmp / "elsewhere.md"
        secret.write_text("outside the skill\n")
        (hives / "skills-hive/skills/discover-outcomes/references/elsewhere.md").symlink_to(secret)
        out = self.tmp / "out"
        r = self.export("codex", out, hives=hives, skills=["discover-outcomes"])
        self.assertFalse(r["qualified"])
        self.assertIn("links outside the skill", r["components"][0]["reason"])
        self.assertFalse(out.exists())


class Validator(Base):
    def test_a_manifest_violation_rejects_the_whole_package(self):
        b = self.bundle(plugin={"name": "demo"})
        v = ex.validate(b)
        self.assertIn("$schema is required", v["plugin"])
        self.assertEqual(ex.simulate_load(b, json.loads((ex.TARGETS / "codex.json").read_text()), v),
                         {"plugin": "rejected", "skills": [], "skipped": [], "mcp": []})

    def test_a_bad_name_or_unknown_schema_version_is_fatal(self):
        self.assertTrue(ex.validate(self.bundle(plugin={"$schema": PLUGIN_ID, "name": "Demo--x"}))["plugin"])
        shutil.rmtree(self.tmp / "bundle")
        self.assertTrue(ex.validate(self.bundle(plugin={"$schema": PLUGIN_ID.replace("1.0.0", "2.0.0"),
                                                        "name": "demo"}))["plugin"])

    def test_an_mcp_version_mismatch_disables_mcp_but_skills_still_load(self):
        b = self.bundle(mcp={"$schema": MCP_ID.replace("1.0.0", "1.1.0"), "mcpServers": {}})
        v = ex.validate(b)
        self.assertTrue(v["mcp"])
        sim = ex.simulate_load(b, json.loads((ex.TARGETS / "grok-build.json").read_text()), v)
        self.assertEqual(sim["skills"], ["discover-outcomes"])
        self.assertTrue(sim["mcp"][0][1].startswith("MCP disabled"))

    def test_an_invalid_server_skips_only_itself(self):
        servers = {"ok": {"type": "stdio", "command": "uvx", "args": ["x"]},
                   "shell": {"type": "stdio", "command": "uvx mcp-server-fetch"},
                   "plain-http": {"type": "streamable-http", "url": "http://tools.example.com/mcp"},
                   "loopback": {"type": "streamable-http", "url": "http://127.0.0.1:8080/mcp"},
                   "userinfo": {"type": "sse", "url": "https://me:pw@tools.example.com/mcp"},
                   "twice": {"type": "streamable-http", "url": "https://tools.example.com/mcp",
                             "headers": {"X-Key": "a", "x-key": "b"}},
                   "both": {"type": "stdio", "command": "uvx", "url": "https://tools.example.com"},
                   "reserved": {"type": "stdio", "command": "uvx", "env": {"PLUGIN_ROOT": "/"}}}
        b = self.bundle(mcp={"$schema": MCP_ID, "mcpServers": servers})
        v = ex.validate(b)
        self.assertEqual(v["mcp"], [])
        self.assertEqual(sorted(v["servers"]), ["both", "plain-http", "reserved", "shell", "twice", "userinfo"])
        sim = dict(ex.simulate_load(b, json.loads((ex.TARGETS / "codex.json").read_text()), v)["mcp"])
        self.assertEqual(sim["shell"], "skipped: invalid entry")
        self.assertIn("isn't documented", sim["ok"])

    def transports_bundle(self):
        servers = {"local": {"type": "stdio", "command": "uvx", "args": ["x"]},
                   "remote": {"type": "streamable-http", "url": "https://tools.example.com/mcp"},
                   "legacy": {"type": "sse", "url": "https://tools.example.com/sse"}}
        b = self.bundle(mcp={"$schema": MCP_ID, "mcpServers": servers})
        v = ex.validate(b)
        self.assertEqual((v["mcp"], v["servers"]), ([], {}))
        return b, v

    def test_each_transport_loads_only_where_its_target_documents_it_for_a_plugin(self):
        """#464: Codex documents streamable-http and Grok Build documents stdio; the rest stay open."""
        b, v = self.transports_bundle()
        expect = {"codex": {"remote": "would load", "local": "isn't documented", "legacy": "isn't documented"},
                  "grok-build": {"local": "would load", "remote": "isn't documented", "legacy": "isn't documented"}}
        for target, rows in expect.items():
            with self.subTest(target=target):
                sim = dict(ex.simulate_load(b, json.loads((ex.TARGETS / f"{target}.json").read_text()), v)["mcp"])
                for server, says in rows.items():
                    self.assertIn(says, sim[server], server)
                    self.assertNotIn("skipped", sim[server], "silence in the docs isn't a refusal")

    def test_a_transport_documented_as_not_loading_is_skipped(self):
        b, v = self.transports_bundle()
        profile = json.loads((ex.TARGETS / "codex.json").read_text())
        mcp = profile["components"]["mcp"]
        mcp["unsupported"] = ["sse"]
        mcp["transport_evidence"]["sse"] = {"source": "https://example.com/docs", "quote": "SSE isn't supported"}
        self.assertEqual(ex.transport_errors(mcp), [])
        sim = dict(ex.simulate_load(b, profile, v)["mcp"])
        self.assertEqual(sim["legacy"], "skipped: the target documents that sse doesn't load from a plugin")
        self.assertIn("would load over streamable-http", sim["remote"])

    def test_a_transport_claim_needs_a_quote_a_source_and_a_date(self):
        base = {"support": "portable", "evidence": "x", "transports": ["stdio"], "transports_checked": "2026-12-17",
                "transport_evidence": {"stdio": {"source": "https://example.com", "quote": "q"}}}
        self.assertEqual(ex.transport_errors(base), [])
        cases = {"no evidence": ({"transport_evidence": {}}, "needs transport_evidence"),
                 "plain http source": ({"transport_evidence": {"stdio": {"source": "http://example.com", "quote": "q"}}},
                                       "needs transport_evidence"),
                 "no date": ({"transports_checked": ""}, "transports_checked"),
                 "unknown transport": ({"transports": ["websocket"], "transport_evidence": {"websocket": {
                     "source": "https://example.com", "quote": "q"}}}, "isn't an Agent Plugins transport"),
                 "both lists": ({"unsupported": ["stdio"]}, "in both transports and unsupported"),
                 "stray evidence": ({"transport_evidence": {"stdio": {"source": "https://example.com", "quote": "q"},
                                                            "sse": {"source": "https://example.com", "quote": "q"}}},
                                    "which no list claims")}
        for case, (change, says) in cases.items():
            with self.subTest(case=case):
                errs = ex.transport_errors({**base, **change})
                self.assertTrue(any(says in e for e in errs), errs)
        self.assertEqual(ex.transport_errors({"support": "portable", "evidence": "x", "transports": []}), [],
                         "an empty list needs no date: it claims nothing")

    def test_an_invalid_skill_is_skipped_alone(self):
        b = self.bundle(skills=("discover-outcomes", "patricia"))
        (b / "skills" / "patricia").rename(b / "skills" / "patricia-copy")
        v = ex.validate(b)
        self.assertIn("name 'patricia' doesn't match its directory 'patricia-copy'", v["skills"]["patricia-copy"])
        self.assertNotIn("discover-outcomes", v["skills"])

    def test_a_named_file_missing_from_the_package_fails(self):
        b = self.bundle()
        (b / "skills/discover-outcomes/references/outcome-brief.md").unlink()
        errs = ex.validate(b)["skills"]["discover-outcomes"]
        self.assertTrue(any("references/outcome-brief.md" in e and "isn't in the package" in e for e in errs), errs)

    def test_skills_that_isnt_a_directory_is_invalid(self):
        b = self.bundle(skills=())
        (b / "skills").write_text("not a directory\n")
        self.assertEqual(ex.validate(b)["skill_location"], ["skills isn't a directory"])

    def test_paths_that_escape_the_package_are_refused(self):
        b = self.bundle()
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text("---\nname: away\ndescription: x\n---\n")
        (b / "skills" / "away").mkdir()
        (b / "skills" / "away" / "SKILL.md").symlink_to(outside / "SKILL.md")
        (b / "assets").symlink_to(outside, target_is_directory=True)
        (b / "mcp.json").write_text(json.dumps({"$schema": MCP_ID, "mcpServers": {
            "up": {"type": "stdio", "command": "./../bin/server"},
            "cwd": {"type": "stdio", "command": "uvx", "cwd": "./../"}}}))
        v = ex.validate(b)
        self.assertIn("assets leads outside the package", v["paths"])
        self.assertIn("SKILL.md leads outside the package", v["skills"]["away"])
        self.assertTrue(any("must be a bare name or a ./ path inside the package" in e for e in v["servers"]["up"]))
        self.assertIn("cwd './../' leads outside the package", v["servers"]["cwd"])

    def test_a_link_inside_the_package_is_allowed(self):
        b = self.bundle()
        os.symlink("outcome-brief.md", b / "skills/discover-outcomes/references/brief-link.md")
        self.assertEqual(ex.validate(b)["paths"], [])


if __name__ == "__main__":
    unittest.main()
