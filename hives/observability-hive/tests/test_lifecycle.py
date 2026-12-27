"""observability-hive's ownership and lifecycle projection (scripts/lifecycle.py): states
only beside the records that show them, declared apart from observed, changes that need
review, coverage, and one tenant at a time. Synthetic passports, audit logs and signals
only; nothing is written but the fixtures."""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lifecycle", HIVE / "scripts" / "lifecycle.py")
lifecycle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lifecycle)
export, check_signals, check_audit = lifecycle.export, lifecycle.check_signals, lifecycle.check_audit

NOW = datetime(2030, 3, 10, 12, 0, tzinfo=timezone.utc)
SHA = "a" * 64
PINS = "sha256:" + "1" * 64
PERMISSIONS = {"granted": ["fs.read"], "approval": ["vcs.push"], "never": ["infra.change"]}


def passport(name, **changes):
    p = {"passport": name, "version": 3, "owner": "@team-a", "contract": {"capability": "orchestration", "version": 1},
         "policy": {"ruleset": "policy.json", "version": 1}, "permissions": PERMISSIONS, "delegates": ["helper"],
         "pins": {"model": {"publisher": "p", "name": "m", "version": "1"}, "policy": {"sha256": SHA}}}
    return dict(p, **changes)


def row(name, owner="@team-a", evaluated=True, promotion="passes", open_items=(), version=3):
    r = {"passport": name, "version": version, "owner": owner, "capability": "orchestration", "pins": PINS,
         "sha256": SHA, "promotion": {"state": promotion, "refusals": [] if promotion == "passes" else ["held"]},
         "open": [{"id": i, "createdAt": "2030-03-01T00:00:00Z", "overdue": False} for i in open_items],
         "eval": None, "evaluations": []}
    if evaluated:
        r["eval"] = {"baseline": {"result": f"{name}-eval", "met": 3, "of": 3}}
        r["evaluations"] = [{"id": f"{name}-eval", "at": "2030-02-01T00:00:00Z", "outcome": "passed", "pins": PINS,
                             "commit": "abc1234"}]
    return r


class Repo:
    """The repository as the projection reads it, made up."""

    def __init__(self, rows, passports=None, history=None):
        self.rows = {r["passport"]: r for r in rows}
        self.passports = passports or {r["passport"]: passport(r["passport"]) for r in rows}
        self.history = history if history is not None else dict(self.passports)

    def passport(self, name):
        return self.passports.get(name, {})

    def purpose(self, capability):
        return f"what {capability} is for"

    def card(self, name):
        return False

    def proposed_at(self, name):
        return "2030-01-01T00:00:00Z"

    def pins(self, p):
        return PINS

    def passport_at(self, name, commit):
        return self.history.get(name)


def signal(name, at, tenant="tenant-a", adapter=None, **correlation):
    s = {"contract": "1.0", "kind": "event", "name": name, "tenant": tenant,
         "source": {"producer": "workflows-hive/engine", "version": "test"},
         "conventions": {"genai": "v0.1.0", "core": "v1.45.0"}, "observedAt": at, "basis": "measured",
         "correlation": correlation, "attributes": {}}
    if adapter:
        s["source"]["adapter"] = adapter
    assert check_signals.check(s)[0] == [], check_signals.check(s)
    return s


def ref(name, version=3):
    return {"passport": name, "version": version, "sha256": SHA}


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.entries = []

    def audit(self, kind, at="2030-03-09T00:00:00Z", **fields):
        prev = self.entries[-1]["hash"] if self.entries else check_audit.GENESIS
        e = {"seq": len(self.entries) + 1, "at": at, "prev": prev, "kind": kind, **fields}
        e["hash"] = check_audit.entry_hash(e)
        assert check_audit.entry_problems(e) == [], check_audit.entry_problems(e)
        self.entries.append(e)

    def write(self, signals=(), tenant="tenant-a", **scope):
        """The scope file and its sources, as a tenant would keep them."""
        sources = {}
        if self.entries:
            (self.tmp / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.entries))
            sources["audit"] = ["audit.jsonl"]
        if signals:
            folder = self.tmp / "signals" / export.folder(tenant)
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "signals-2030-03-09.jsonl", "a") as f:
                f.writelines(json.dumps(s) + "\n" for s in signals)
            sources["signals"] = "signals"
        path = self.tmp / "scope.json"
        path.write_text(json.dumps({"tenant": "tenant-a", "product": "ai-hive", "sources": sources, **scope}))
        return path

    def project(self, repo, signals=(), **scope):
        out = lifecycle.build(self.write(signals, **scope), "tenant-a", now=NOW, repo=repo)
        return {a["agent"]: a for a in out["agents"]}, out

    def test_the_listing_reads_the_audit_log_the_scope_gives_and_no_other(self):
        seen = {}

        class Module:
            @staticmethod
            def roster(queue, results, now, audit):
                seen["audit"] = audit
                return []
        queue, beside, other = self.tmp / "queue", self.tmp / "audit.jsonl", self.tmp / "b" / "audit.jsonl"
        with mock.patch.object(lifecycle, "roster", lambda: Module):
            for given, expected in (([other, beside], beside), ([other], other), ([], lifecycle.HERE / "no-audit"),
                                    ([other, self.tmp / "c" / "audit.jsonl"], lifecycle.HERE / "no-audit")):
                with self.subTest(given=given):
                    lifecycle.Repo(queue, audit=given)
                    self.assertEqual(seen["audit"], expected)

    @staticmethod
    def states(agent):
        return [s["state"] for s in agent["states"]]

    @staticmethod
    def flags(agent):
        return [f["flag"] for f in agent["flags"]]

    def test_a_passport_alone_is_proposed_never_deployed(self):
        agents, out = self.project(Repo([row("barry")]))
        barry = agents["barry"]
        self.assertEqual(self.states(barry), ["proposed", "onboarded", "approved"])
        self.assertEqual(barry["unknown"][0]["state"], "deployed")
        self.assertEqual(barry["freshness"], "unknown", "no evidence reads unknown, never healthy")
        self.assertEqual(out["coverage"]["noRuntimeEvidence"], ["barry"])
        self.assertEqual(out["coverage"]["signals"], "not given")
        for s in barry["states"]:
            self.assertIn("source", s)

    def test_an_ownerless_agent_is_flagged_and_one_seen_with_no_passport_is_unlisted(self):
        self.audit("run.started", agent=ref("barry"), runId="run_1")
        self.audit("delegation", agent=ref("barry"), runId="run_1", step="s1", delegate=ref("ghost", 1),
                   grant="sha256:" + "2" * 64, context=[])
        agents, out = self.project(Repo([row("barry", owner="")]))
        self.assertEqual(agents["barry"]["owner"]["reference"], None)
        self.assertIn("ownerless", self.flags(agents["barry"]))
        self.assertIn("unapproved-connection", self.flags(agents["barry"]))
        [ghost] = out["unlisted"]
        self.assertEqual((ghost["agent"], ghost["why"]), ("ghost", "no passport in the listing, so no owner"))
        self.assertEqual((ghost["lastSeen"], ghost["evidence"][0]["seq"]), ("2030-03-09T00:00:00Z", 2))
        self.assertNotIn("ghost", agents, "evidence never adds an agent to the listing")

    def test_a_missing_eval_is_flagged_and_never_approved(self):
        agents, _ = self.project(Repo([row("explore", evaluated=False, promotion="no eval")]))
        explore = agents["explore"]
        self.assertEqual(self.states(explore), ["proposed"])
        self.assertIn("missing-eval", self.flags(explore))

    def test_a_trace_is_never_approval(self):
        span = signal("io.werkrbee.approval.answered", "2030-03-09T00:00:00Z", agent="barry", agentVersion=3)
        agents, _ = self.project(Repo([row("barry", evaluated=False, promotion="no eval")]), [span])
        self.assertNotIn("approved", self.states(agents["barry"]))
        self.assertEqual(agents["barry"]["freshness"], "fresh")

    def test_a_permission_change_since_approval_needs_review(self):
        now = passport("barry", permissions=dict(PERMISSIONS, granted=["fs.read", "shell.exec"]))
        repo = Repo([row("barry", open_items=["sha256:" + "3" * 64])], {"barry": now}, {"barry": passport("barry")})
        agents, _ = self.project(repo)
        [changed] = [f for f in agents["barry"]["flags"] if f["flag"] == "changed-since-approval"]
        self.assertTrue(changed["detail"].startswith("permissions changed since barry-eval"))
        self.assertEqual(changed["review"], ["sha256:" + "3" * 64], "points at what is open, creates nothing")
        self.assertIn("review-due", self.states(agents["barry"]))

    def test_an_open_items_text_cant_look_like_another_line(self):
        item_id = "sha256:a\n  x\x1b[8m" + "3" * 64
        listed = row("barry", open_items=[item_id])
        listed["open"][0]["createdAt"] = "2030-03-09T00:00:00Z"
        agents, _ = self.project(Repo([listed]))
        lines = lifecycle.detail(agents["barry"])
        self.assertTrue(all(c.isprintable() for line in lines for c in line), lines)
        self.assertIn("review item sha256:a\\n  x\\x1b[8m", "\n".join(lines))

    def test_an_unreadable_approval_is_unknown_not_unchanged(self):
        agents, _ = self.project(Repo([row("barry")], history={}))
        self.assertNotIn("changed-since-approval", self.flags(agents["barry"]))
        self.assertIn("changed", [u["state"] for u in agents["barry"]["unknown"]])

    def test_declared_and_observed_are_kept_apart(self):
        self.audit("run.started", agent=ref("barry"), runId="run_1")
        self.audit("step.decided", runId="run_1", step="s1", action="vcs.push", decision="paused", rules=["r"])
        self.audit("step.decided", runId="run_1", step="s2", action="infra.change", decision="allowed", rules=["r"])
        self.audit("approval.answered", runId="run_1", step="s1", decision="approved", by="usr_1", via="cli",
                   item="sha256:" + "4" * 64)
        agents, _ = self.project(Repo([row("barry")]))
        barry = agents["barry"]
        self.assertEqual(barry["declared"]["permissions"], PERMISSIONS)
        self.assertEqual(barry["observed"]["actions"]["vcs.push"]["paused"], 1)
        self.assertEqual([f["detail"] for f in barry["flags"] if f["flag"] == "undeclared-action"],
                         ["infra.change was allowed, but the passport doesn't declare it"])
        self.assertTrue(barry["effective"].startswith("not verified"))
        self.assertEqual(barry["decisions"][0]["decision"], "approved")
        self.assertNotIn("usr_1", json.dumps(barry), "a person's id stays in the audit log")

    def test_retirement_needs_evidence_and_absent_telemetry_is_not_it(self):
        old = signal("io.werkrbee.change.deployed", "2029-12-01T00:00:00Z", agent="barry", agentVersion=3,
                     deployment="prod-a")
        agents, _ = self.project(Repo([row("barry")]), [old])
        self.assertNotIn("retired", self.states(agents["barry"]))
        self.assertEqual(agents["barry"]["freshness"], "stale")
        self.assertIn("stale", self.flags(agents["barry"]))
        retired = signal("io.werkrbee.agent.retired", "2030-03-01T00:00:00Z", agent="barry", agentVersion=3)
        agents, _ = self.project(Repo([row("barry")]), [retired])
        barry = agents["barry"]
        self.assertEqual(self.states(barry)[-2:], ["deployed", "retired"])
        self.assertEqual(barry["states"][-1]["source"]["name"], "io.werkrbee.agent.retired")
        self.assertEqual(barry["observed"]["deployments"], ["prod-a"])

    def test_conflicting_sources_are_both_shown_and_neither_is_picked(self):
        retired = signal("io.werkrbee.agent.retired", "2030-03-01T00:00:00Z", adapter="other-harness",
                         agent="barry", agentVersion=3)
        later = signal("io.werkrbee.change.deployed", "2030-03-05T00:00:00Z", agent="barry", agentVersion=4,
                       deployment="prod-a")
        agents, _ = self.project(Repo([row("barry")]), [retired, later], adapters=["other-harness"])
        barry = agents["barry"]
        self.assertEqual({"deployed", "retired"} & set(self.states(barry)), {"deployed", "retired"})
        conflicts = [f["detail"] for f in barry["flags"] if f["flag"] == "conflict"]
        self.assertEqual(len(conflicts), 2)
        self.assertTrue(conflicts[0].startswith("retired at 2030-03-01T00:00:00Z, but seen after it"))
        self.assertEqual(conflicts[1], "evidence names version 4, but the listing has version 3")

    def test_a_deployment_record_shows_deployed_and_an_older_version_says_so(self):
        self.audit("rollback", agent=ref("barry", 2), by="usr_1", via="cli", record="sha256:" + "5" * 64)
        agents, _ = self.project(Repo([row("barry")]))
        barry = agents["barry"]
        self.assertEqual(barry["states"][3]["state"], "deployed")
        self.assertEqual(barry["states"][3]["source"]["source"], "audit")
        self.assertIn("version-differs", self.flags(barry))

    def test_a_stale_import_is_flagged_and_an_unapproved_one_isnt_read(self):
        old = signal("io.werkrbee.change.deployed", "2030-01-01T00:00:00Z", adapter="other-harness",
                     agent="barry", agentVersion=3, deployment="prod-a")
        stray = signal("io.werkrbee.agent.retired", "2030-03-09T00:00:00Z", adapter="unvetted", agent="barry")
        agents, out = self.project(Repo([row("barry")]), [old, stray], adapters=["other-harness"])
        self.assertIn("stale-import", self.flags(agents["barry"]))
        self.assertNotIn("retired", self.states(agents["barry"]), "an unapproved adapter's claim isn't read")
        self.assertEqual(out["coverage"]["signals"]["imported"]["other-harness"]["state"], "stale")
        self.assertEqual(out["coverage"]["signals"]["unapproved"], {"unvetted": 1})

    def test_a_broken_audit_chain_is_read_up_to_the_break_and_the_rest_counted(self):
        self.audit("run.started", agent=ref("barry"), runId="run_1")
        self.audit("step.decided", runId="run_1", step="s1", action="infra.change", decision="allowed", rules=["r"])
        self.entries[1]["decision"] = "denied"  # edited after it was written
        agents, out = self.project(Repo([row("barry")]))
        self.assertEqual((out["coverage"]["audit"]["verified"], out["coverage"]["audit"]["unverified"]), (1, 1))
        self.assertEqual(agents["barry"]["observed"]["actions"], {})

    def test_another_tenants_signal_refuses_the_read(self):
        theirs = signal("io.werkrbee.change.deployed", "2030-03-09T00:00:00Z", tenant="tenant-b", agent="barry",
                        agentVersion=3)
        path = self.write([theirs], tenant="tenant-a")
        with self.assertRaises(lifecycle.CrossTenant):
            lifecycle.build(path, "tenant-a", now=NOW, repo=Repo([row("barry")]))

    def test_a_scope_reads_for_its_own_tenant_and_product_only(self):
        path = self.write()
        with self.assertRaisesRegex(lifecycle.ScopeError, "denied: this scope is for another tenant"):
            lifecycle.build(path, "tenant-b", now=NOW, repo=Repo([row("barry")]))
        path = self.write(product="acme")
        with self.assertRaisesRegex(lifecycle.ScopeError, "#65"):
            lifecycle.build(path, "tenant-a", now=NOW, repo=Repo([row("barry")]))
        path = self.write(clients=["c1"])
        with self.assertRaisesRegex(lifecycle.ScopeError, "names no caller"):
            lifecycle.build(path, "tenant-a", now=NOW, repo=Repo([row("barry")]))
        path = self.write(agents=["nobody"])
        with self.assertRaisesRegex(lifecycle.ScopeError, "no passport"):
            lifecycle.build(path, "tenant-a", now=NOW, repo=Repo([row("barry")]))

    def test_the_command_reads_this_repositorys_passports_and_changes_nothing(self):
        self.audit("run.started", agent=ref("barry", 6), runId="run_1")
        path = self.write([signal("io.werkrbee.run.started", "2030-03-09T00:00:00Z", agent="barry",
                                  agentVersion=6, runId="run_1")])
        before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lifecycle.main(["list", "--scope", str(path), "--tenant", "tenant-a", "--json"])
        listing = json.loads(out.getvalue())
        self.assertEqual(sorted(a["agent"] for a in listing["agents"]), lifecycle.roster().personas())
        self.assertEqual(listing["tenant"], "tenant-a")
        self.assertEqual(before, {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()})
        with contextlib.redirect_stdout(io.StringIO()) as text:
            lifecycle.main(["show", "barry", "--scope", str(path), "--tenant", "tenant-a"])
        self.assertIn("unknown   deployed: no deployment record was read", text.getvalue())
        with self.assertRaises(SystemExit) as denied:
            lifecycle.main(["list", "--scope", str(path), "--tenant", "tenant-b"])
        self.assertIn("denied", str(denied.exception.code))


if __name__ == "__main__":
    unittest.main()
