"""Tests for scripts/team.py: a team's definition, its configuration digest, its limits
against what the engine enforces, its synthetic cases and its results.

Offline, with synthetic copies of the repo's team and passports.

Run from the repo root: python3 -m unittest discover -s hives/agents-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tm = load(HIVE / "scripts" / "team.py", "team")
ENFORCED = tm.engine_module().ENFORCED_LIMITS
TEAM = "review-team"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.teams, self.passports, self.mcp = self.tmp / "teams", self.tmp / "passports", self.tmp / "servers"
        shutil.copytree(tm.TEAMS_DIR, self.teams)
        shutil.copytree(tm.PASSPORTS_DIR, self.passports)
        shutil.copytree(tm.MCP_SERVERS, self.mcp)
        self.path = self.teams / TEAM / "team.json"
        self.original = json.loads(self.path.read_text())

    def write(self, t):
        self.path.write_text(json.dumps(t))

    def changed(self, **fields):
        t = json.loads(json.dumps(self.original))
        t.update(fields)
        return t

    def approval(self, **fields):
        return self.changed(approval=dict(self.original["approval"], **fields))

    def problems(self, t=None):
        if t is not None:
            self.write(t)
        return tm.check(self.path, self.passports, mcp_dir=self.mcp)

    def config(self):
        return tm.config(json.loads(self.path.read_text()), ENFORCED, self.passports, mcp_dir=self.mcp)


class Definition(Base):
    def test_the_repos_teams_are_valid(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tm.main(["validate"]), 0)
        self.assertRegex(out.getvalue(), r"^OK  \d+ teams? valid")

    def test_a_team_links_passports_and_copies_none_of_them(self):
        member = self.original["members"][0]
        self.assertEqual(set(member), {"passport", "version", "sha256", "route"})
        self.assertNotIn("permissions", self.original)
        self.assertNotIn("budget", self.original)

    def test_what_a_team_must_get_right(self):
        lead = json.loads((self.passports / "barry" / "passport.json").read_text())
        members = self.original["members"]
        links = self.original["links"]
        for name, t, expected in (
            ("unknown field", self.changed(grants=["deploy"]), "unknown field 'grants'"),
            ("stale pin", self.changed(members=[dict(members[0], sha256="0" * 64)] + members[1:]),
             f"pins passport barry v{lead['version']} 000000000000, but it is now v{lead['version']}"),
            ("lead outside", self.changed(lead="security-review"), "lead security-review isn't a member"),
            ("unknown harness", self.changed(members=[dict(members[0], route={"harness": "nope"})] + members[1:]),
             "route harness 'nope' isn't in harnesses.json"),
            ("hosted without a card", self.changed(members=members[:2] + [dict(members[2], route={"hosted": "explore"})]
                                                   + members[3:]), "no Agent Card at cards/explore/card.json"),
            ("link the passport refuses", self.changed(links=links + [{"from": "explore", "to": "patricia",
                                                                       "handoffs": ["diff"]}]),
             "explore's passport doesn't list patricia in delegates"),
            ("unreached member", self.changed(links=links[:2]), "patricia is a member no link from the lead reaches"),
            ("over the lead's budget", self.changed(limits=dict(self.original["limits"], usd=lead["budget"]["usd"] + 1)),
             "limits.usd is 6, more than the lead's passport allows"),
            ("required with no figure", self.changed(limits=dict(self.original["limits"], required=["rate"])),
             "limits.required names rate, but the team gives no figure for it"),
            ("stop required, not set", self.changed(limits=dict(self.original["limits"], stop=False)),
             "limits.required names stop, so limits.stop must be true"),
            ("unknown action", self.changed(forbids=[{"id": "x", "actions": ["fs.read", "teleport.go"], "reason": "r"}]),
             "teleport.go isn't an action"),
            ("nobody named", {k: v for k, v in self.original.items() if k != "approval"}, "missing 'approval'"),
            ("an empty list", self.approval(approvers=[]), "approval.approvers has 0 items"),
            ("one named twice", self.approval(approvers=["usr_a", "usr_a"]), "approval.approvers lists an item twice"),
            ("a handle", self.approval(approvers=["@werkrbee"]), "approval.approvers[0] doesn't match"),
            ("an email", self.approval(approvers=["jo@example.com"]), "who couldn't answer"),
            ("a passport", self.approval(approvers=["usr_a", "Barry"]), "names Barry, a passport"),
            ("unknown identity", self.approval(identity="typed"), "approval.identity must be one of recorded, verified"),
            ("verified over recorded passports", self.approval(identity="verified"),
             "approval.identity is verified, but passport patricia's eval.approval.identity isn't"),
            ("unknown tool", self.changed(tools=[{"server": "nowhere", "members": ["barry"]}]),
             "no MCP server at hives/mcp-hive/servers/nowhere/mcp.json"),
        ):
            with self.subTest(name):
                self.assertTrue(any(expected in p for p in self.problems(t)), self.problems(t))

    def test_links_that_form_a_cycle_are_refused(self):
        self.assertTrue(tm.has_cycle({"a": ["b"], "b": ["c"], "c": ["a"]}))
        self.assertFalse(tm.has_cycle({"a": ["b", "c"], "b": ["c"]}))


class Configuration(Base):
    def test_a_material_change_gives_a_new_configuration(self):
        before = self.config()
        self.assertEqual(self.config(), before)  # stable when nothing changes
        members = self.original["members"]
        for name, change in (
            ("route", lambda: self.write(self.changed(members=[dict(members[0], route={"harness": "grok-build"})]
                                                      + members[1:]))),
            ("handoff", lambda: self.write(self.changed(links=[dict(x, handoffs=["path"]) for x in self.original["links"]]))),
            ("topology", lambda: self.write(self.changed(links=self.original["links"][:2],
                                                         members=members[:2] + members[3:]))),
            ("limit", lambda: self.write(self.changed(limits=dict(self.original["limits"], depth=0)))),
            ("approver", lambda: self.write(self.approval(approvers=["usr_next"]))),
            ("tool config", lambda: (self.mcp / "fetch" / "mcp.json").write_text('{"name": "fetch", "changed": true}')),
            ("passport", lambda: self.repin("explore", budget={"usd": 0.25, "tokens": 200000, "seconds": 600})),
        ):
            with self.subTest(name):
                self.write(self.original)
                shutil.copy(tm.MCP_SERVERS / "fetch" / "mcp.json", self.mcp / "fetch" / "mcp.json")
                change()
                self.assertNotEqual(self.config(), before)

    def repin(self, persona, **fields):
        path = self.passports / persona / "passport.json"
        p = json.loads(path.read_text())
        p.update(fields, version=p["version"] + 1)
        path.write_text(json.dumps(p))

    def test_the_configuration_covers_each_members_contract_by_its_content(self):
        t = json.loads(self.path.read_text())
        found = tm.parts(t, ENFORCED, self.passports, mcp_dir=self.mcp)
        for m in t["members"]:
            name = json.loads((self.passports / m["passport"] / "passport.json").read_text())["contract"]["capability"]
            self.assertEqual(found["contracts"][name], tm.vp.file_sha256(tm.HIVE / "contracts" / name / "contract.json"))
            self.assertIn(f"contract {name}", tm.named(found))

    def test_limits_say_what_the_engine_enforces_and_what_is_only_declared(self):
        t = self.changed(limits=dict(self.original["limits"], rate=60))
        self.assertEqual(tm.limits(t, ENFORCED), {
            "enforced": ["depth", "fanout", "usd", "tokens", "seconds", "stop"], "declared": ["rate"],
            "unsupported": []})
        t["limits"]["required"] = ["rate", "depth"]
        self.assertEqual(tm.limits(t, ENFORCED)["unsupported"], ["rate"])
        self.assertEqual(tm.limits(t, ENFORCED - {"depth"})["unsupported"], ["rate", "depth"])

    def test_the_leads_budget_is_the_tighter_of_its_passports_and_the_teams(self):
        lead = json.loads((self.passports / "barry" / "passport.json").read_text())
        self.assertEqual(tm.budget(self.original, lead), {"usd": 3, "tokens": 1000000, "seconds": 2400})


class Results(Base):
    def entry(self, outcomes, t=None):
        t = t or self.original
        return tm.result(t, self.config(), outcomes, ENFORCED, "2026-12-04T00:00:00Z", "2026-12-04-review-team-check")

    def errors(self, entry):
        path = self.tmp / "results.jsonl"
        path.write_text(json.dumps(entry) + "\n")
        found = []
        tm.ck.check_results(path, found.append)
        return found

    def test_a_check_names_the_configuration_it_tested_and_passes_only_with_every_case_met(self):
        passed = self.entry([(cid, True, "") for cid, _ in tm.CASES])
        self.assertEqual((passed["kind"], passed["outcome"], passed["team"]["config"]), ("check", "passed", self.config()))
        self.assertEqual(self.errors(passed), [])
        missed = self.entry([(cid, cid != "stop-whole-job", "") for cid, _ in tm.CASES])
        self.assertEqual((missed["outcome"], missed["team"]["missed"]), ("failed", ["stop-whole-job"]))
        self.assertEqual(self.errors(missed), [])

    def test_a_check_with_a_required_limit_unenforced_fails(self):
        t = self.changed(limits=dict(self.original["limits"], rate=60, required=["rate"]))
        entry = self.entry([(cid, True, "") for cid, _ in tm.CASES], t)
        self.assertEqual((entry["outcome"], entry["team"]["unsupported"]), ("failed", ["rate"]))

    def test_knowledge_hive_refuses_a_team_check_that_misreports(self):
        entry = self.entry([(cid, cid != "stop-whole-job", "") for cid, _ in tm.CASES])
        entry["outcome"] = "passed"
        self.assertTrue(any("has outcome failed, not passed" in e for e in self.errors(entry)))
        entry = dict(self.entry([(cid, True, "") for cid, _ in tm.CASES]), kind="eval")
        self.assertTrue(any("only a check result has a team object" in e for e in self.errors(entry)))

    def test_the_teams_synthetic_cases_are_met_offline(self):
        outcomes = tm.run_cases(self.original)
        self.assertEqual([cid for cid, _, _ in outcomes], [cid for cid, _ in tm.CASES])
        self.assertEqual([(cid, note) for cid, met, note in outcomes if not met], [])

    def test_a_held_reason_cant_look_like_another_line(self):
        run = tm.engine_module()
        with mock.patch.object(tm, "engine_module", return_value=run), \
                mock.patch.object(run, "Engine", return_value=run.Engine(self.tmp / "runs")), \
                mock.patch.object(tm, "approval", return_value=["no\nheld: x\x1b[8m"]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tm.main(["approval", TEAM, "--use", "u", "--tenant", "t"]), 1)
        self.assertEqual("held: no\\nheld: x\\x1b[8m\n", out.getvalue())
        with mock.patch.object(tm, "engine_module", return_value=run), \
                mock.patch.object(run.Engine, "items", side_effect=run.EngineError("no\nheld: x\x1b[8m")), \
                mock.patch.object(run, "Engine", return_value=run.Engine(self.tmp / "runs")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tm.main(["approval", TEAM, "--use", "u", "--tenant", "t"]), 1)
        self.assertEqual("held: no\\nheld: x\\x1b[8m\n", out.getvalue())

    def test_a_case_that_cant_finish_isnt_met(self):
        broken = dict(self.original, lead="nobody")
        self.assertTrue(all(not met for _, met, _ in tm.run_cases(broken)))


if __name__ == "__main__":
    unittest.main()
