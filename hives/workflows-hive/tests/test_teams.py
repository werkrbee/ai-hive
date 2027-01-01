"""Tests for an agent team's job in the engine: the approval gate, the team's links,
handoffs, limits and forbidden combinations, its shared budget and the whole-job stop.

Offline, with stub workers and synthetic copies of the repo's team and passports.

Run from the repo root: python3 -m unittest discover -s hives/workflows-hive/tests
"""
import contextlib
import io
import itertools
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]
import run as engine  # noqa: E402
import synthetic_keys as keys  # noqa: E402

tm = engine.team_module()
TEAM = "review-team"
APPROVER = json.loads((engine.TEAMS_DIR / "review-team" / "team.json").read_text())["approval"]["approvers"][0]
USE = "review a pull request against the Charter"
LINEUP = "hives/rules-hive/examples/lineup-etiquette/policy.json"  # it extends the Charter's


def echo(inp, _key, _cap):
    return inp, {"usd": 0.001, "tokens": 10}


def slow(inp, _key, _cap):
    time.sleep(1.1)
    return inp, {"usd": 0.001, "tokens": 10}


def item(kind, text="synthetic"):
    return {"kind": kind, "text": text}


class Broken:
    """A tracer every call to which fails, as a collector that is down would."""
    dropped = 0

    def __getattr__(self, name):
        raise ConnectionError("the collector is down")


class TeamBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.teams, self.passports = self.tmp / "teams", self.tmp / "passports"
        shutil.copytree(engine.TEAMS_DIR, self.teams)
        shutil.copytree(engine.PASSPORTS_DIR, self.passports)
        (self.teams / TEAM / "results.jsonl").unlink(missing_ok=True)  # each test records its own evidence
        self.e = self.make()

    def make(self, tracer=None):
        return engine.Engine(self.tmp / "runs", workers={"echo": echo, "slow": slow}, log=lambda *a: None,
                             passports_dir=self.passports, teams_dir=self.teams, tracer=tracer)

    def edit(self, **fields):
        path = self.teams / TEAM / "team.json"
        t = json.loads(path.read_text())
        for key, value in fields.items():
            if key == "limits":
                t["limits"].update(value)
            else:
                t[key] = value
        path.write_text(json.dumps(t))

    def team(self):
        return tm.load_team(TEAM, self.teams, self.passports)

    def config(self):
        return tm.config(self.team(), engine.ENFORCED_LIMITS, self.passports)

    def evidence(self, missed=()):
        """Record a check of the current configuration, as team.py check --record does."""
        t = self.team()
        outcomes = [(cid, cid not in missed, "") for cid, _ in tm.CASES]
        path = self.teams / TEAM / "results.jsonl"
        n = len(path.read_text().splitlines()) if path.is_file() else 0
        entry = tm.result(t, self.config(), outcomes, engine.ENFORCED_LIMITS,
                          datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), f"2026-12-04-{TEAM}-check-{n}")
        with open(path, "a") as f:
            f.write(json.dumps(entry) + "\n")
        return entry

    def ask(self, use=USE, tenant="tenant-a"):
        return self.e.team_request(self.team(), self.config(), use, tenant, {"owner": "@werkrbee", "review": "test"})

    def approved(self, use=USE, tenant="tenant-a", **edits):
        if edits:
            self.edit(**edits)
        self.evidence()
        self.e.answer_item(self.ask(use, tenant)["id"], "approved", by=APPROVER)

    def lead(self, tenant="tenant-a", use=USE):
        return self.e.open("job", team=TEAM, use=use, tenant=tenant)

    def archive(self):
        """Archive the audit log as a person does: the log and its approval anchor move
        together (plugins-hive's README, "When the audit log fails its check")."""
        folder = self.e.audit_path.with_name("archived")
        folder.mkdir()
        self.e.audit_path.rename(folder / self.e.audit_path.name)
        anchor = engine.check_audit.anchor_path(self.e.audit_path)
        if anchor.exists():
            anchor.rename(folder / anchor.name)


class Gate(TeamBase):
    def test_a_team_job_starts_only_once_a_person_approves_its_use_on_checked_evidence(self):
        with self.assertRaisesRegex(engine.EngineError, "no check is recorded against this configuration"):
            self.lead()
        self.evidence(missed=["stop-whole-job"])
        with self.assertRaisesRegex(engine.EngineError, "didn't pass \\(stop-whole-job\\)"):
            self.lead()
        self.evidence()
        with self.assertRaisesRegex(engine.EngineError, "no person has approved"):
            self.lead()
        asked = self.ask()
        with self.assertRaisesRegex(engine.EngineError, "is waiting for a person"):
            self.lead()
        self.e.answer_item(asked["id"], "denied", by=APPROVER, reason="not this quarter")
        with self.assertRaisesRegex(engine.EngineError, "was denied \\(not this quarter\\)"):
            self.lead()
        self.e.answer_item(self.ask()["id"], "approved", by=APPROVER)
        run = self.lead()
        self.assertEqual((run["agent"]["passport"], run["team"]["config"], run["team"]["tenant"]),
                         ("barry", self.config(), "tenant-a"))
        self.assertEqual(run["budget"], {"usd": 3, "tokens": 1000000, "seconds": 2400})  # tighter than Barry's
        self.assertFalse(list((self.tmp / "runs").glob("*.json"))[1:])  # the refused starts left no run
        log = (self.tmp / "audit.jsonl")
        kinds = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
        self.assertEqual(kinds.count("team.requested"), 2)
        self.assertEqual(kinds.count("team.answered"), 2)
        self.assertEqual(engine.check_audit.check(log), [])

    def test_approval_reads_members_from_the_engines_passports_not_the_hives(self):
        """#449: team.approval reads members' passports from the folder the engine was given,
        the ones load_team and config checked, not team.py's module-level PASSPORTS_DIR, nor
        approval's own default, which was bound to that folder when team.py loaded."""
        self.approved()
        tm, empty = engine.team_module(), self.tmp / "no-passports"
        empty.mkdir()
        with mock.patch.object(tm, "PASSPORTS_DIR", empty), \
                mock.patch.dict(tm.approval.__kwdefaults__, passports_dir=empty):
            run = self.lead()  # either read would raise FileNotFoundError: the folder has nobody
        self.assertEqual(run["agent"]["passport"], "barry")

    def test_approval_evaluates_members_from_the_engines_passports_not_the_hives(self):
        """#449: the trust evaluation of an evaluated member (barry) reads the engine's
        passports too: trust_eval, as team.py loads it, finds none in the hive's folder."""
        self.approved()
        tm, empty = engine.team_module(), self.tmp / "no-hive"
        (empty / "passports").mkdir(parents=True)
        real = tm.load

        def load(path, name):
            module = real(path, name)
            if name == "trust_eval":
                module.HIVE = empty  # its default folder, empty/passports, has nobody
            return module
        with mock.patch.object(tm, "load", load):
            run = self.lead()  # a default read would hold "member barry: no passport at ..."
        self.assertEqual(run["agent"]["passport"], "barry")

    def test_the_latest_request_is_the_one_the_log_wrote_last_whatever_its_creation_time(self):
        """A request made three times in one second takes :00, :01 and :02; a different
        request made a real second later takes :01, so createdAt alone puts it second-last."""
        self.evidence()
        at = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)
        self.e.clock = lambda: at

        def ask(review):
            return self.e.team_request(self.team(), self.config(), USE, "tenant-a",
                                       {"owner": "@werkrbee", "review": review})
        a = [ask("first") for _ in range(3)]
        at += timedelta(seconds=1)
        b = ask("second")
        self.assertEqual([i["createdAt"][-3:] for i in a + [b]], ["00Z", "01Z", "02Z", "01Z"])
        self.e.answer_item(a[-1]["id"], "approved", by=APPROVER)
        self.e.answer_item(b["id"], "denied", by=APPROVER, reason="the second review found a problem")
        self.assertEqual(self.e.items(None)[-1]["id"], a[-1]["id"])  # createdAt order alone takes A's approval
        with self.assertRaisesRegex(engine.EngineError, f"its approval {b['id']} was denied"):
            self.lead()

    def test_an_approve_and_a_deny_in_the_same_second_resolve_by_the_logs_order(self):
        """#449: two different requests made in the same second share createdAt; the one the
        audit log wrote last decides, whichever answer it carries and whatever the filenames."""
        self.evidence()
        at = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)
        self.e.clock = lambda: at

        def ask(review):
            return self.e.team_request(self.team(), self.config(), USE, "tenant-a",
                                       {"owner": "@werkrbee", "review": review})
        first, second = ask("first"), ask("second")
        self.assertEqual(first["createdAt"], second["createdAt"])
        self.e.answer_item(second["id"], "denied", by=APPROVER, reason="the later review")
        self.e.answer_item(first["id"], "approved", by=APPROVER)  # answered last, but asked first
        with self.assertRaisesRegex(engine.EngineError, f"its approval {second['id']} was denied"):
            self.lead()
        third = ask("third")  # the same second again: now the latest
        self.assertEqual(third["createdAt"], first["createdAt"])
        self.e.answer_item(third["id"], "approved", by=APPROVER)
        self.assertEqual(self.lead()["agent"]["passport"], "barry")

    def denied_later(self):
        """A approved, then B, for the same use, denied: B's denial is what holds the job.
        Returns B and the audit log's lines, B's team.requested entry at its index."""
        self.approved()
        b = self.ask()
        self.e.answer_item(b["id"], "denied", by=APPROVER, reason="no longer")
        with self.assertRaisesRegex(engine.EngineError, "was denied \\(no longer\\)"):
            self.lead()
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        at = next(n for n, line in enumerate(lines) if json.loads(line).get("item") == b["id"])
        return b, lines, at

    # Each answer is backed by the audit log (#497): the queue item alone isn't evidence.

    def rewrite(self, item, **answer):
        """Write an answer into a queue item by hand, as someone with write access to the
        queue folder could, without the engine or the log."""
        path = self.e.item_path(item["id"])
        written = json.loads(path.read_text())
        written.update(status="answered", answer=dict(written.get("answer") or {}, **answer))
        path.write_text(json.dumps(written))

    def test_an_answer_edited_in_the_queue_holds_the_job(self):
        self.evidence()
        b = self.ask()
        self.e.answer_item(b["id"], "denied", by=APPROVER, reason="not yet")
        self.rewrite(b, decision="approved")
        with self.assertRaisesRegex(engine.EngineError, f"its approval {b['id']} has no matching team.answered entry"):
            self.lead()

    def test_an_answer_with_no_log_entry_holds_the_job(self):
        self.evidence()
        b = self.ask()
        self.rewrite(b, decision="approved", by=APPROVER, via="cli", at="2026-12-13T00:00:00Z")
        with self.assertRaisesRegex(engine.EngineError, "the queue item alone isn't evidence a person answered"):
            self.lead()

    def test_an_approval_moved_to_another_tenant_or_use_in_the_queue_holds_the_job(self):
        for field, value in (("tenant", "tenant-b"), ("use", "another use")):
            with self.subTest(field=field):
                self.approved()
                a = [i for i in self.e.items(None) if i["kind"] == "team"][-1]
                path = self.e.item_path(a["id"])
                written = json.loads(path.read_text())
                written["source"][field] = value  # same ID and file: only its contents changed
                path.write_text(json.dumps(written))
                with self.assertRaisesRegex(engine.EngineError, f"queue item {a['id']} was edited after it was written"):
                    self.lead(**{field: value})
                path.write_text(json.dumps(dict(written, source=a["source"])))

    def test_a_later_denial_deleted_from_the_queue_holds_the_job(self):
        b, _, _ = self.denied_later()
        self.e.item_path(b["id"]).unlink()  # A's approval would decide again
        with self.assertRaisesRegex(engine.EngineError, f"the audit log names queue item {b['id']} for this "
                                    "configuration, but it's missing from the queue"):
            self.lead()

    def test_a_planted_chain_after_a_cut_log_holds_the_job(self):
        """#496's planted chain: B's entries cut off the log's end, then copies of B planted a
        second apart back past the log's start, so current() drops B and A's approval, which
        the log does back, would decide. Backing answers can't catch it; the approval anchor,
        which records B's answer, does (#519)."""
        self.evidence()
        at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=2)
        self.e.clock = lambda: at

        def ask(review):
            return self.e.team_request(self.team(), self.config(), USE, "tenant-a",
                                       {"owner": "@werkrbee", "review": review})
        self.e.answer_item(ask("first")["id"], "approved", by=APPROVER)
        at += timedelta(seconds=5)  # B, a different request, asked later and denied
        b = ask("second")
        self.e.answer_item(b["id"], "denied", by=APPROVER, reason="no longer")
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        cut = next(n for n, line in enumerate(lines) if json.loads(line).get("item") == b["id"])
        self.e.audit_path.write_text("".join(lines[:cut]))
        with self.assertRaisesRegex(engine.EngineError, "the log was cut short"):
            self.lead()  # the cut alone is held
        start = json.loads(lines[0])["at"]
        created = datetime.strptime(b["createdAt"], "%Y-%m-%dT%H:%M:%SZ")
        while created.strftime("%Y-%m-%dT%H:%M:%SZ") >= start:
            created -= timedelta(seconds=1)
            copy = dict(b, createdAt=created.strftime("%Y-%m-%dT%H:%M:%SZ"), status="open", answer=None)
            copy["id"] = engine.check_audit.digest({k: copy[k] for k in ("kind", "source", "present", "createdAt")})
            self.e.item_path(copy["id"]).write_text(json.dumps(copy))
        with self.assertRaisesRegex(engine.EngineError, "the audit log fails its check"):
            self.lead()

    def test_a_log_cut_before_a_later_denial_holds_the_job(self):
        b, lines, at = self.denied_later()
        self.e.audit_path.write_text("".join(lines[:at]))  # as an older backup restored would
        with self.assertRaisesRegex(engine.EngineError, "the log was cut short"):
            self.lead()  # the approval anchor still records B's answer

    def test_nothing_about_a_team_is_written_while_the_log_is_cut_short(self):
        b, lines, at = self.denied_later()
        self.e.audit_path.write_text("".join(lines[:at]))
        anchor = engine.check_audit.anchor_path(self.e.audit_path).read_text()
        with self.assertRaisesRegex(engine.EngineError, "the log was cut short; nothing about packages, teams or "
                                    "quality is written"):
            self.ask()  # a new request would chain onto the cut and move the anchor past it
        self.assertEqual(engine.check_audit.anchor_path(self.e.audit_path).read_text(), anchor)

    def test_a_log_edited_before_a_later_denial_holds_the_job(self):
        b, lines, at = self.denied_later()
        entry = json.loads(lines[at])
        entry["team"] = "sha256:" + "0" * 64  # its hash no longer matches: the chain breaks here
        self.e.audit_path.write_text("".join(lines[:at]) + json.dumps(entry) + "\n" + "".join(lines[at + 1:]))
        with self.assertRaisesRegex(engine.EngineError, "the audit log fails its check"):
            self.lead()

    def test_without_a_readable_log_the_job_is_held(self):
        self.denied_later()
        self.e.audit_path.unlink()
        with self.assertRaisesRegex(engine.EngineError, "there's no readable audit log"):
            self.lead()

    def test_asking_again_after_an_archive_opens_the_job(self):
        real = self.e.clock  # the old requests were made long before the new log begins
        self.e.clock = lambda: datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.approved()
        self.lead()
        self.e.clock = real
        self.archive()  # as a person archiving it does
        with self.assertRaisesRegex(engine.EngineError, "there's no readable audit log"):
            self.lead()
        asked = self.ask()
        with self.assertRaisesRegex(engine.EngineError, "is waiting for a person"):
            self.lead()  # the old requests don't hold, and the new one decides
        self.e.answer_item(asked["id"], "approved", by=APPROVER)
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_an_archive_with_nothing_asked_since_holds_the_job(self):
        real = self.e.clock
        self.e.clock = lambda: datetime(2026, 1, 5, tzinfo=timezone.utc)
        self.approved()
        self.e.clock = real
        self.archive()
        self.ask(tenant="tenant-b")  # an unrelated request starts the new log
        with self.assertRaisesRegex(engine.EngineError, "no person has approved"):
            self.lead()  # the approval in the archived log no longer counts

    def test_a_request_repeated_just_before_an_archive_doesnt_hold_once_asked_again(self):
        """Made three times in the second before the archive, the request's copies take that
        second and the next two, so two of them are no earlier than the new log's start."""
        self.evidence()
        just_before = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)
        real = self.e.clock
        self.e.clock = lambda: just_before
        copies = [self.ask() for _ in range(3)]
        self.assertEqual(len({c["createdAt"] for c in copies}), 3)
        self.e.clock = real
        self.archive()
        asked = self.ask()
        self.e.answer_item(asked["id"], "approved", by=APPROVER)
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_one_tenants_approval_doesnt_open_another_tenants_job_or_another_use(self):
        self.approved(tenant="tenant-a")
        with self.assertRaisesRegex(engine.EngineError, "for tenant tenant-b: .*no person has approved"):
            self.lead(tenant="tenant-b")
        with self.assertRaisesRegex(engine.EngineError, "no person has approved"):
            self.lead(use="deploy to production")
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_a_team_job_names_its_use_and_tenant_and_starts_under_its_lead(self):
        self.approved()
        with self.assertRaisesRegex(engine.EngineError, "names the use it is approved for and its tenant"):
            self.e.open("job", team=TEAM, use=USE, tenant=" ")
        with self.assertRaisesRegex(engine.EngineError, "starts under its lead, barry"):
            self.e.open("job", team=TEAM, use=USE, tenant="tenant-a", passport="explore")

    def test_an_individual_agents_passing_score_doesnt_stand_in_for_the_teams_check(self):
        for persona in ("barry", "patricia"):  # each member's own evaluation passes
            self.assertEqual(engine.load_script("agents-hive", "trust_eval").promotion(persona, self.e), [])
        self.e.answer_item(self.ask()["id"], "approved", by=APPROVER)  # a person approved, but no team check ran
        with self.assertRaisesRegex(engine.EngineError, "no check is recorded"):
            self.lead()

    def test_only_a_named_approver_opens_the_teams_job(self):
        self.evidence()
        asked = self.e.team_request(self.team(), self.config(), USE, "tenant-a", {"approval": self.team()["approval"]})
        for decision, reason in (("approved", None), ("denied", "no")):
            with self.subTest(decision), self.assertRaisesRegex(engine.EngineError, "isn't one of those who may answer"):
                self.e.answer_item(asked["id"], decision, by="usr_other", reason=reason)
        refusals = [json.loads(line) for line in self.e.audit_path.read_text().splitlines()][-2:]
        self.assertEqual([(e["kind"], e["decision"], e["by"], e["why"]) for e in refusals],
                         [("answer.refused", "approved", "usr_other", "not-named"),
                          ("answer.refused", "denied", "usr_other", "not-named")])
        with self.assertRaisesRegex(engine.EngineError, "is waiting for a person"):
            self.lead()
        self.e.answer_item(asked["id"], "approved", by=APPROVER)
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_the_approval_command_checks_against_the_keys_it_is_given(self):
        team = self.team()
        with mock.patch.object(tm, "load_team", lambda name: team), \
                mock.patch.object(tm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), \
                mock.patch.object(tm, "approval", return_value=["held"]) as asked, \
                contextlib.redirect_stdout(io.StringIO()):
            tm.main(["approval", TEAM, "--use", USE, "--tenant", "tenant-a", "--approvers", "their-keys"])
        self.assertEqual(asked.call_args.kwargs["keys"], "their-keys")

    def test_the_approval_command_holds_on_a_file_it_cant_read(self):
        team = self.team()
        self.e.queue_dir.mkdir(parents=True, exist_ok=True)
        (self.e.queue_dir / "bad.json").write_text("[]")
        with mock.patch.object(tm, "load_team", lambda name: team), \
                mock.patch.object(tm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tm.main(["approval", TEAM, "--use", USE, "--tenant", "tenant-a"]), 1)
        self.assertIn("held: queue file bad.json can't be read", out.getvalue())

    def test_the_request_command_presents_the_teams_approvers(self):
        team = self.team()
        with mock.patch.object(tm, "load_team", lambda name: team), \
                mock.patch.object(tm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tm.main(["request", TEAM, "--use", USE, "--tenant", "tenant-a", "--review", "test"]), 0)
        item, = self.e.items()
        self.assertEqual(item["present"]["approval"], {"approvers": [APPROVER], "identity": "recorded"})
        self.assertIn(f"one of its approvers ({APPROVER})", out.getvalue())
        with self.assertRaisesRegex(engine.EngineError, "isn't one of those who may answer"):
            self.e.answer_item(item["id"], "approved", by="usr_other")

    def test_a_copy_of_the_item_whose_id_isnt_text_holds_the_team(self):
        self.approved()
        asked, = self.e.items(None)
        for bad in (["x"], {"x": 1}):
            (self.e.queue_dir / "copy.json").write_text(json.dumps(dict(asked, id=bad)))
            with self.subTest(id=bad):
                with self.assertRaisesRegex(engine.EngineError, "copy.json can't be read as an item .its ID isn't the one its file is named for"):
                    self.lead()
                with mock.patch.object(engine.check_audit, "misnamed", lambda *a: None), \
                        self.assertRaisesRegex(engine.EngineError, "was edited after it was written"):
                    self.lead()  # what decides holds on one it is given, too

    def test_a_denial_in_a_file_named_for_another_item_holds_and_isnt_shown(self):
        self.approved()
        asked, = self.e.items(None)
        denied = dict(asked, answer=dict(asked["answer"], decision="denied", reason="synthetic-secret"))
        (self.e.queue_dir / "copy.json").write_text(json.dumps(denied))
        with self.assertRaisesRegex(engine.EngineError, "copy.json can't be read as an item") as held:
            self.lead()
        self.assertNotIn("synthetic-secret", str(held.exception))

    def test_an_approval_by_someone_unnamed_holds_though_the_log_backs_it(self):
        self.evidence()
        self.e.answer_item(self.ask()["id"], "approved", by="usr_other")  # this item presents no approvers
        with self.assertRaisesRegex(engine.EngineError, "answered by usr_other, who isn't one of its approvers; ask again"):
            self.lead()
        self.e.answer_item(self.ask()["id"], "approved", by=APPROVER)
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_a_verified_team_opens_only_on_a_signed_answer_whose_key_is_still_listed(self):
        members = json.loads((self.teams / TEAM / "team.json").read_text())["members"]
        for m in members:
            path = self.passports / m["passport"] / "passport.json"
            p = json.loads(path.read_text())
            if "eval" in p:
                p["eval"]["approval"]["identity"] = "verified"
                path.write_text(json.dumps(p))
                m["sha256"] = engine.load_script("agents-hive", "validate_passports").digest(p)
        self.edit(members=members, approval={"approvers": [APPROVER], "identity": "verified"})
        self.evidence()
        self.e.answer_item(self.ask()["id"], "approved", by=APPROVER)
        with self.assertRaisesRegex(engine.EngineError, "without the proof of who gave it"):
            self.lead()
        asked = self.e.team_request(self.team(), self.config(), USE, "tenant-a", {"approval": self.team()["approval"]})
        self.e.approvers = self.tmp / "approvers"
        self.e.approvers.write_text(keys.line(APPROVER, "one"))
        with self.assertRaisesRegex(engine.EngineError, "needs proof of who answers it"):
            self.e.answer_item(asked["id"], "approved", by=APPROVER)
        said = []
        self.e.log = said.append
        self.e.answer_item(asked["id"], "approved", by=APPROVER, sign=keys.signer("one"))
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")
        self.assertTrue([s for s in said if engine.signed_answers.LIMIT in s])
        self.e.approvers.write_text("")
        with self.assertRaisesRegex(engine.EngineError, "no key is registered for .*; ask again with team.py request"):
            self.lead()

    def verified(self):
        """The team and its evaluated members ask for proof, with APPROVER's key registered."""
        members = json.loads((self.teams / TEAM / "team.json").read_text())["members"]
        for m in members:
            path = self.passports / m["passport"] / "passport.json"
            p = json.loads(path.read_text())
            if "eval" in p:
                p["eval"]["approval"]["identity"] = "verified"
                path.write_text(json.dumps(p))
                m["sha256"] = engine.load_script("agents-hive", "validate_passports").digest(p)
        self.edit(members=members, approval={"approvers": [APPROVER], "identity": "verified"})
        self.evidence()
        self.e.approvers = self.tmp / "approvers"
        self.e.approvers.write_text(keys.line(APPROVER, "one"))

    def test_a_request_dressed_up_for_the_person_and_put_back_never_opens(self):
        """The queue folder's writer asks for a harmful use, edits the item to look harmless, has
        it signed, and restores it: the signature covers only the ID (#572's review)."""
        self.verified()
        harmful = "give the agent production write access"
        asked = self.e.team_request(self.team(), self.config(), harmful, "tenant-prod", {"approval": self.team()["approval"]})
        path = self.e.item_path(asked["id"])
        genuine = path.read_bytes()
        path.write_text(json.dumps(dict(asked, source=dict(asked["source"], use="read a README", tenant="sandbox"))))
        with self.assertRaisesRegex(engine.EngineError, "can't be answered: its contents"):
            self.e.answer_item(asked["id"], "approved", by=APPROVER, sign=keys.signer("one"))
        path.write_bytes(genuine)
        with self.assertRaisesRegex(engine.EngineError, "is waiting for a person"):
            self.lead("tenant-prod", harmful)

    def test_a_members_drift_is_checked_against_the_same_keys(self):
        self.verified()
        asked = self.e.team_request(self.team(), self.config(), USE, "tenant-a", {"approval": self.team()["approval"]})
        self.e.answer_item(asked["id"], "approved", by=APPROVER, sign=keys.signer("one"))
        passport, sha = engine.load_passport("patricia", self.passports)
        drift = self.e.drift({"passport": "patricia", "version": passport["version"], "sha256": sha}, "2026-12-04-patricia-eval",
                             {"summary": "fell", "approval": passport["eval"]["approval"]})
        with self.assertRaisesRegex(engine.EngineError, "member patricia: drift .* holds promotion"):
            self.lead()
        self.e.answer_item(drift["id"], "approved", by=APPROVER, sign=keys.signer("one"))
        self.assertEqual(self.lead()["team"]["tenant"], "tenant-a")

    def test_a_signed_answer_and_its_log_entry_must_agree(self):
        self.evidence()
        self.e.approvers = self.tmp / "approvers"
        self.e.approvers.write_text(keys.line(APPROVER, "one"))
        item = self.e.answer_item(self.ask()["id"], "approved", by=APPROVER, sign=keys.signer("one"))
        self.lead()
        for proof in (None, dict(item["answer"]["verified"], method="ssh-sk-pin"), "\ud800",
                      dict(item["answer"]["verified"], signature="\ud800")):
            answer = {k: v for k, v in item["answer"].items() if k != "verified"}
            self.e.item_path(item["id"]).write_text(json.dumps(dict(item, answer=dict(answer, verified=proof))))
            with self.subTest(proof=str(proof)[:30].encode("ascii", "replace")), \
                    self.assertRaisesRegex(engine.EngineError, "no matching team.answered entry"):
                self.lead()

    def test_an_item_that_cant_be_read_holds_the_team(self):
        self.approved()
        asked, = self.e.items(None)
        for change, why in (({"source": ["x"]}, "its source isn't an object"),
                            ({"answer": ["x"]}, "its answer isn't an object"),
                            ({"present": {"review": "\ud800"}}, "was edited after it was written")):
            self.e.item_path(asked["id"]).write_text(json.dumps(dict(asked, **change)))
            with self.subTest(change=str(change).encode("ascii", "replace")), \
                    self.assertRaisesRegex(engine.EngineError, why):
                self.lead()

    def test_drift_on_a_member_holds_the_team(self):
        self.approved()
        passport, sha = engine.load_passport("patricia")
        agent = {"passport": "patricia", "version": passport["version"], "sha256": sha}
        self.e.drift(agent, "2026-12-04-patricia-eval", {"summary": "fell below its baseline"})
        with self.assertRaisesRegex(engine.EngineError, "member patricia: drift .* holds promotion"):
            self.lead()


class Evidence(TeamBase):
    def test_a_material_change_makes_prior_team_evidence_unusable(self):
        self.approved()
        self.lead()
        before = self.config()
        changes = {
            "route": lambda: self.edit(members=[dict(m, route={"harness": "grok-build"}) if m["passport"] == "explore"
                                                else m for m in self.team()["members"]]),
            "handoff": lambda: self.edit(links=[dict(link, handoffs=["diff", "path"]) for link in self.team()["links"]]),
            "limit": lambda: self.edit(limits={"fanout": 3}),
            "forbids": lambda: self.edit(forbids=[]),
            "tool": lambda: self.edit(tools=[{"server": "huggingface", "members": ["barry"]}]),
        }
        original = (self.teams / TEAM / "team.json").read_text()
        for name, change in changes.items():
            with self.subTest(name):
                (self.teams / TEAM / "team.json").write_text(original)
                change()
                self.assertNotEqual(self.config(), before)
                with self.assertRaisesRegex(engine.EngineError, "no check is recorded against this configuration"):
                    self.lead()

    def test_a_changed_member_passport_voids_the_team_until_repinned_and_rechecked(self):
        self.approved()
        path = self.passports / "explore" / "passport.json"
        p = json.loads(path.read_text())
        p.update(version=p["version"] + 1, budget=dict(p["budget"], usd=0.25))
        path.write_text(json.dumps(p))
        with self.assertRaisesRegex(engine.EngineError, "pins passport explore v1 .* re-pin it"):
            self.lead()
        digest = engine.validate_passports.digest(p)
        self.edit(version=2, members=[dict(m, version=p["version"], sha256=digest) if m["passport"] == "explore"
                                      else m for m in json.loads((self.teams / TEAM / "team.json").read_text())["members"]])
        with self.assertRaisesRegex(engine.EngineError, "no check is recorded against this configuration"):
            self.lead()

    def test_a_job_keeps_the_configuration_it_was_approved_for(self):
        self.approved()
        run = self.lead()
        self.edit(limits={"fanout": 2})
        with self.assertRaisesRegex(engine.EngineError, "has changed since"):
            self.e.delegate(self.e.load(run["runId"]), "map", "explore", [item("question")])

    def changed_member(self):
        """Change a member's passport and re-pin it, as a reviewed change to the team would."""
        path = self.passports / "explore" / "passport.json"
        p = json.loads(path.read_text())
        p.update(version=p["version"] + 1, budget=dict(p["budget"], usd=0.25))
        path.write_text(json.dumps(p))
        self.edit(members=[dict(m, version=p["version"], sha256=engine.validate_passports.digest(p))
                           if m["passport"] == "explore" else m for m in self.team_file()["members"]])

    def team_file(self):
        return json.loads((self.teams / TEAM / "team.json").read_text())

    def test_a_model_turn_is_never_called_once_the_team_has_changed(self):
        team, passport = self.teams / TEAM / "team.json", self.passports / "explore" / "passport.json"
        kept = team.read_text(), passport.read_text()
        file_sha256 = tm.vp.file_sha256
        policy = mock.patch.object(tm.vp, "file_sha256", lambda path: "0" * 64 if Path(path).name == "policy.json"
                                   else file_sha256(path))
        gone = mock.patch.object(tm.vp, "file_sha256", side_effect=FileNotFoundError("policy.json"))
        cases = {
            "the team file": (lambda: self.edit(limits={"fanout": 2}), "what changed: the team file\\)"),
            "a member, re-pinned": (self.changed_member, "what changed: explore's passport, the team file\\)"),
            "a member, not re-pinned": (lambda: passport.write_text(kept[1].replace("0.5", "0.4")), "explore"),
            "a policy": (policy.start, "policy.json doesn't match its pin"),
            "an unreadable policy": (gone.start, "FileNotFoundError: policy.json"),
            "an invalid team": (lambda: team.write_text("{"), TEAM),
        }
        self.approved()
        for name, (change, why) in cases.items():
            with self.subTest(name):
                run, calls = self.lead(), []

                def call(key):
                    calls.append(key)
                    return "hi", {"usd": 0.01, "tokens": 10}
                self.e.turn(run, "t1", call)
                before = self.e.load(run["runId"])
                self.assertNotEqual(kept[1], kept[1].replace("0.5", "0.4"))
                change()
                try:
                    with self.assertRaisesRegex(engine.EngineError, why):
                        self.e.turn(run, "t2", call)
                    self.assertEqual(self.e.turn(run, "t1", call), "hi")  # a recorded reply is no new call
                    with self.assertRaisesRegex(engine.EngineError, why):
                        self.e.finish(run, "done")
                finally:
                    mock.patch.stopall()
                    team.write_text(kept[0])
                    passport.write_text(kept[1])
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.e.load(run["runId"]), before)  # what it did and spent is kept, and it is open
                self.e.turn(run, "t2", call)  # the configuration it was approved for is back
                self.assertEqual(self.e.finish(run, "done")["status"], "completed")
                self.assertEqual((len(calls), run["cost"]["usd"]), (2, 0.02))

    def test_a_file_that_cant_be_read_is_a_refusal_that_names_it_on_every_way_in(self):
        self.approved()
        run = self.lead()
        self.e.workers["worker"] = lambda *_: self.fail("a worker ran")
        self.e.append(run, {"id": "s1", "worker": "worker", "input": {}})
        kept = self.e.load(run["runId"])
        contract, leads = (json.loads((self.passports / who / "passport.json").read_text())["contract"]["capability"]
                           for who in ("explore", "barry"))
        policy = json.loads((self.passports / "barry" / "passport.json").read_text())["policy"]["ruleset"]
        deep = b"[" * 200000 + b"]" * 200000
        files = {"the lead's passport": (self.passports / "barry" / "passport.json", "passport barry"),
                 "a member's passport": (self.passports / "explore" / "passport.json", "passport explore"),
                 "a member's contract": (tm.HIVE / "contracts" / contract / "contract.json", f"{contract}/contract.json"),
                 "the lead's contract": (tm.HIVE / "contracts" / leads / "contract.json", f"{leads}/contract.json"),
                 "a policy": (tm.REPO_ROOT / policy, policy),
                 "the harness registry": (tm.REGISTRY, "harnesses.json"),
                 "the team": (self.teams / TEAM / "team.json", f"team {TEAM}"),
                 "the team's results": (self.teams / TEAM / "results.jsonl", f"{TEAM}/results.jsonl")}
        read_bytes, read_text = Path.read_bytes, Path.read_text
        ways = {
            "turn": lambda: self.e.turn(self.e.load(run["runId"]), "t1", lambda key: self.fail("the model was called")),
            "execute": lambda: self.e.execute(self.e.load(run["runId"])),
            "resume": lambda: self.make().resume(run["runId"]),
            "delegate": lambda: self.e.delegate(self.e.load(run["runId"]), "map", "explore", [item("question")])}
        for (what, (path, named)), (how, body) in itertools.product(files.items(), {
                "not UTF-8": b"\xff\xfe{", "not an object": b"[]", "null": b"null", "nested too deep": deep, "not allowed": None}.items()):
            if what == "the team's results" and how in ("not an object", "null", "nested too deep"):
                continue  # its lines are read one by one, and each is reported already

            def raw(p, path=path, body=body):
                if Path(p).resolve() != path.resolve():
                    return read_bytes(p)
                if body is None:
                    raise PermissionError(13, "Permission denied", str(p))
                return body
            for way, go in ways.items():
                with self.subTest(what=what, how=how, way=way), mock.patch.object(Path, "read_bytes", raw), \
                        mock.patch.object(Path, "read_text", lambda p, *a, **k: raw(p).decode("utf-8")), \
                        self.assertRaisesRegex(engine.EngineError, re.escape(named)):
                    go()
        now_ = self.e.load(run["runId"])
        self.assertEqual({k: now_[k] for k in ("status", "cost", "turns")}, {k: kept[k] for k in ("status", "cost", "turns")})
        self.assertEqual({s["status"] for s in now_["steps"].values()}, {"not_started"})

    def test_content_that_cant_be_encoded_or_a_closed_folder_is_a_refusal_that_names_it(self):
        """Half of a surrogate pair is valid JSON with no UTF-8, so no digest; and before Python
        3.14 asking whether a file is there raises when its folder can't be opened."""
        self.approved()
        run = self.lead()
        self.e.workers["worker"] = lambda *_: self.fail("a worker ran")
        self.e.append(run, {"id": "s1", "worker": "worker", "input": {}})
        ways = {
            "turn": lambda: self.e.turn(self.e.load(run["runId"]), "t1", lambda key: self.fail("the model was called")),
            "execute": lambda: self.e.execute(self.e.load(run["runId"])),
            "resume": lambda: self.make().resume(run["runId"]),
            "delegate": lambda: self.e.delegate(self.e.load(run["runId"]), "map", "explore", [item("question")]),
            "start": self.lead}
        read_text, is_file = Path.read_text, Path.is_file

        def refused(what, named, patch):
            for way, go in ways.items():
                with self.subTest(what=what, way=way), patch(), \
                        self.assertRaisesRegex(engine.EngineError, re.escape(named)):
                    go()

        def edited(path, change):
            value = json.loads(path.read_text())
            change(value)
            text = json.dumps(value)
            self.assertIn("\\ud83d", text)
            return lambda: mock.patch.object(Path, "read_text", lambda p, *a, **k: text if Path(p) == path
                                             else read_text(p, *a, **k))

        def closed(path):
            def there(p):
                if Path(p) == path:
                    raise PermissionError(13, "Permission denied", str(p))
                return is_file(p)
            return lambda: mock.patch.object(Path, "is_file", there)
        half, model = "\ud83d", {"publisher": "a", "name": "\ud83d", "version": "1"}
        contract = tm.HIVE / "contracts"
        for who in ("barry", "explore"):
            passport = self.passports / who / "passport.json"
            refused(f"{who}'s passport", f"{who}/passport.json", edited(passport, lambda p: p["pins"].update(model=model)))
            name = json.loads(passport.read_text())["contract"]["capability"]
            refused(f"{who}'s contract folder", f"{name}/contract.json can't be read (", closed(contract / name / "contract.json"))
        refused("the team", f"team {TEAM} is invalid", edited(self.teams / TEAM / "team.json",
                                                   lambda t: t["forbids"][0].update(reason=half)))
        refused("the registry", "harnesses.json", edited(tm.REGISTRY, lambda r: [h.update(note=half)
                                                                                for h in r["harnesses"]]))
        now_ = self.e.load(run["runId"])
        self.assertEqual((now_["status"], now_["turns"]), ("working", {}))
        self.assertEqual({s["status"] for s in now_["steps"].values()}, {"not_started"})

    def test_whatever_goes_wrong_reading_the_configuration_is_a_refusal(self):
        self.approved()
        run = self.lead()
        for target, name in ((tm, "load_team"), (tm, "parts"), (tm, "digest"), (tm, "named"),
                             (tm.vp, "digest")):
            with self.subTest(name), mock.patch.object(target, name, side_effect=RuntimeError("odd")):
                with self.assertRaisesRegex(engine.EngineError, "RuntimeError: odd"):
                    self.e.turn(run, "t1", lambda key: self.fail("the model was called"))
                with self.assertRaisesRegex(engine.EngineError, "RuntimeError: odd"):
                    self.lead()

    def reworded(self, path, old, new):
        """While active, the file at path reads with old as new, and nothing on disk changes."""
        text = path.read_text().replace(old, new)
        self.assertNotEqual(text, path.read_text())
        read_bytes, read_text = Path.read_bytes, Path.read_text

        def same(p):
            return Path(p).resolve() == path.resolve()
        both = contextlib.ExitStack()
        both.enter_context(mock.patch.object(Path, "read_bytes", lambda p: text.encode() if same(p) else read_bytes(p)))
        both.enter_context(mock.patch.object(Path, "read_text", lambda p, *a, **k: text if same(p)
                                             else read_text(p, *a, **k)))
        return both

    def refused_until_put_back(self, run, change, named):
        """Under change, run's next call, a new job and its result are refused, naming named."""
        def never(_key):
            self.fail("the model was called")
        with change:
            for go in (lambda: self.e.turn(run, "t1", never), lambda: self.e.finish(run, "done")):
                with self.assertRaisesRegex(engine.EngineError, f"what changed: {re.escape(named)}\\)"):
                    go()
            with self.assertRaisesRegex(engine.EngineError, "no check is recorded against this configuration"):
                self.lead()
        self.assertEqual(self.e.turn(run, "t1", lambda key: ("hi", {})), "hi")

    def test_a_contract_changed_under_the_same_version_stops_the_job_and_voids_the_approval(self):
        self.approved()
        for who in ("barry", "explore"):
            with self.subTest(who):
                name = json.loads((self.passports / who / "passport.json").read_text())["contract"]["capability"]
                path = tm.HIVE / "contracts" / name / "contract.json"
                self.refused_until_put_back(self.lead(), self.reworded(path, '"description": "', '"description": "Now '),
                                            f"contract {name}")

    def under_lineup(self, members=("barry", "patricia", "explore", "code-review")):
        """Put members under a policy that extends the Charter's, and re-pin them. Their evals go,
        since a baseline is evidence for the policy it was recorded under."""
        policy = json.loads((tm.REPO_ROOT / LINEUP).read_text())
        for who in members:
            path = self.passports / who / "passport.json"
            passport = json.loads(path.read_text())
            passport["policy"] = {"ruleset": LINEUP, "version": policy["version"]}
            passport.pop("eval", None)
            passport["pins"].pop("suite", None)
            passport["pins"]["policy"] = {"sha256": tm.vp.file_sha256(tm.REPO_ROOT / LINEUP)}
            path.write_text(json.dumps(passport))
        self.edit(members=[dict(m, sha256=tm.vp.digest(json.loads((self.passports / m["passport"] / "passport.json")
                                                                 .read_text()))) for m in self.team_members()])

    def team_members(self):
        return json.loads((self.teams / TEAM / "team.json").read_text())["members"]

    def test_a_change_to_a_policy_that_a_members_policy_extends_stops_the_job(self):
        self.under_lineup()
        self.approved()
        charter = tm.REPO_ROOT / engine.CHARTER_POLICY
        self.refused_until_put_back(self.lead(), self.reworded(charter, '"reason": "', '"reason": "Now '),
                                    f"policy {engine.CHARTER_POLICY}")

    def test_a_policy_whose_chain_cant_be_followed_is_refused_by_name(self):
        self.under_lineup()
        self.approved()
        run = self.lead()
        for name, ext in (("a loop", LINEUP), ("no such policy", "hives/rules-hive/rules/gone/policy.json"), ("not text", 5)):
            charter = tm.REPO_ROOT / engine.CHARTER_POLICY
            change = self.reworded(charter, '"version":', f'"extends": {json.dumps(ext)}, "version":')
            with self.subTest(name), change, self.assertRaisesRegex(engine.EngineError, "policy.*policy.json"):
                self.e.turn(run, "t1", lambda key: self.fail("the model was called"))

    def test_a_teams_job_runs_under_its_leads_policy_and_no_other(self):
        self.approved()
        workflows = self.tmp / "workflows"
        (workflows / "one").mkdir(parents=True)
        (workflows / "one" / "workflow.json").write_text(json.dumps({
            "name": "one", "description": "x", "version": 1, "inputs": {"type": "object"},
            "steps": [{"id": "s1", "worker": "echo", "input": {}}], "output": {}}))
        self.e.workflows_dir = workflows
        for name, go in (("open", lambda: self.e.open("job", policy=LINEUP, team=TEAM, use=USE, tenant="tenant-a")),
                         ("start", lambda: self.e.start("one", policy=LINEUP, team=TEAM, use=USE, tenant="tenant-a"))):
            with self.subTest(name), self.assertRaisesRegex(
                    engine.EngineError, f"approved under its lead's policy, {engine.CHARTER_POLICY}, not {LINEUP}"):
                go()
        self.assertEqual(list((self.tmp / "runs").glob("run_*")), [])
        run = self.lead()
        self.assertEqual(run["policy"], engine.CHARTER_POLICY)
        del run["policy"]  # which reads as the Charter's, as in any run
        self.assertEqual(self.e.turn(run, "t0", lambda key: ("hi", {})), "hi")
        for other in (LINEUP, None):  # as a record edited, or written before this was checked, may say
            run["policy"] = other
            self.e.save(run)
            with self.subTest(other), self.assertRaisesRegex(engine.EngineError, f"lead's policy, .*, not {other}"):
                self.e.turn(run, "t1", lambda key: self.fail("the model was called"))

    def test_a_job_that_names_no_policy_runs_under_its_leads(self):
        self.under_lineup()
        self.approved()
        run = self.lead()
        self.assertEqual(run["policy"], LINEUP)
        child = self.e.delegate(run, "map", "explore", [item("question")])
        self.assertEqual(child["policy"], LINEUP)
        with self.assertRaisesRegex(engine.EngineError, f"lead's policy, {LINEUP}, not {engine.CHARTER_POLICY}"):
            self.e.open("job", policy=engine.CHARTER_POLICY, team=TEAM, use=USE, tenant="tenant-a")
        self.assertEqual(self.e.open("alone")["policy"], engine.CHARTER_POLICY)

    def test_an_empty_policy_is_refused_and_not_replaced_by_the_default(self):
        self.approved()
        job = {"team": TEAM, "use": USE, "tenant": "tenant-a"}
        for empty in ("", [], {}, 0, False):
            for name, go in (("open", lambda: self.e.open("alone", policy=empty)),
                             ("start", lambda: self.e.start("one", policy=empty)),
                             ("a team's job", lambda: self.e.open("job", policy=empty, **job))):
                with self.subTest(name, policy=empty), self.assertRaisesRegex(engine.EngineError, "policy"):
                    go()
        self.assertEqual(list((self.tmp / "runs").glob("run_*")), [])

    def test_a_helper_runs_under_the_leads_policy_whichever_its_passport_names(self):
        self.under_lineup(members=("explore", "code-review"))
        self.approved()
        run = self.lead()
        self.assertEqual(run["policy"], engine.CHARTER_POLICY)
        child = self.e.delegate(run, "map", "explore", [item("question")])
        self.assertEqual(child["policy"], engine.CHARTER_POLICY)

    def test_a_team_that_changes_while_its_job_starts_is_refused(self):
        self.approved()
        gate = self.e.team_gate

        def then_changed(*args):
            found = gate(*args)
            self.edit(limits={"fanout": 2})
            return found[0], "sha256:" + "0" * 64
        with mock.patch.object(self.e, "team_gate", then_changed), \
                self.assertRaisesRegex(engine.EngineError, "changed while its job was starting"):
            self.lead()

    def test_a_call_lost_before_the_team_changed_stays_unknown_after_it_is_put_back(self):
        self.approved()
        for part in ("step", "turn"):
            with self.subTest(part):
                run, kept, calls = self.lead(), (self.teams / TEAM / "team.json").read_text(), []

                def work(*_):
                    calls.append(1)
                    if len(calls) == 1:
                        raise KeyboardInterrupt  # its process died part way
                    return "done", {"usd": 0.01, "tokens": 10}
                self.e.workers["worker"] = work
                if part == "step":
                    self.e.append(run, {"id": "s1", "worker": "worker", "input": {}})

                def go():
                    now_ = self.e.load(run["runId"])
                    return self.e.execute(now_) if part == "step" else self.e.turn(now_, "t1", work)
                with self.assertRaises(KeyboardInterrupt):
                    go()
                before = self.e.load(run["runId"])
                self.edit(limits={"fanout": 2})
                try:
                    with self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
                        go()
                finally:
                    (self.teams / TEAM / "team.json").write_text(kept)
                self.assertEqual((len(calls), self.e.load(run["runId"])), (1, before))
                go()
                now_ = self.e.load(run["runId"])
                self.assertEqual((len(calls), now_["cost"]["usd"]), (2, 0.01))
                self.assertEqual(self.e.unknown_charges(now_), ["step s1 (attempt 1)" if part == "step"
                                                                else "turn t1 (attempt 1)"])

    def test_a_change_during_a_rollback_stops_its_next_compensation(self):
        self.approved()
        ran = []

        def undo(inp, _key, _cap):
            ran.append(inp["n"])
            if inp["n"] == 2 and change:
                self.edit(limits={"fanout": 2})
            return {}, {}
        self.e.workers["undo"] = undo
        commit = [{"action": "vcs.commit"}]
        plan = {"name": "undoes", "version": 1, "inputs": {}, "output": "done", "steps":
                [{"id": "s0", "worker": "echo", "input": {}}] + [
                 {"id": f"s{n}", "worker": "echo", "input": {}, "actions": commit,
                  "compensate": {"worker": "undo", "input": {"n": n}, "actions": commit}} for n in (1, 2)]}
        team = self.teams / TEAM / "team.json"
        kept, change = team.read_text(), True

        def approve_all(run):  # the lead's passport puts a commit, and undoing one, under approval
            while run["status"] == "input_required":
                run = self.e.approve(run["runId"], by="ci")
            return run
        with mock.patch.object(engine, "load_plan", return_value=plan):
            run = approve_all(self.e.start("undoes", team=TEAM, use=USE, tenant="tenant-a"))
            self.assertEqual(run["status"], "completed", run.get("error"))
            with self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
                approve_all(self.e.rollback(run["runId"], "s0", by="ci", reason="undo it"))
            self.assertEqual(ran, [2])
            team.write_text(kept)
            change = False
            approve_all(self.e.resume(run["runId"]))
        self.assertEqual(ran, [2, 1])

    def test_a_change_during_one_worker_stops_the_next_in_the_same_execution(self):
        self.approved()
        ran = []

        def worker(inp, _key, _cap):
            ran.append(inp["n"])
            if inp["change"]:
                self.edit(limits={"fanout": 2})
            return inp, {"usd": 0.01, "tokens": 10}
        self.e.workers["worker"] = worker
        for change, expected in ((False, [0, 1]), (True, [0])):
            with self.subTest(change=change):
                ran.clear()
                run = self.lead()
                for n in (0, 1):
                    self.e.append(run, {"id": f"s{n}", "worker": "worker", "input": {"n": n, "change": change}})
                if not change:
                    self.assertEqual(self.e.execute(run)["steps"]["s1"]["status"], "completed")
                else:
                    with self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
                        self.e.execute(run)
                    with self.assertRaisesRegex(engine.EngineError, "has changed since"):  # nor on a resume
                        self.make().resume(run["runId"])
                self.assertEqual(ran, expected)
        kept = self.e.load(run["runId"])
        self.assertEqual({sid: s["status"] for sid, s in kept["steps"].items()},
                         {"s0": "completed", "s1": "not_started"})
        self.assertEqual((kept["status"], kept["cost"]["usd"]), ("working", 0.01))
        self.e.cancel(run["runId"], by="ci")  # a person can still end it
        self.assertEqual(self.make().resume(run["runId"])["status"], "cancelled")

    def test_a_planned_job_whose_team_changed_in_its_last_step_has_no_result(self):
        self.approved()
        self.e.workers["worker"] = lambda inp, _key, _cap: (self.edit(limits={"fanout": 2}), ({}, {}))[1]
        plan = {"name": "one", "version": 1, "inputs": {}, "output": "done",
                "steps": [{"id": "only", "worker": "worker", "input": {}}]}
        with mock.patch.object(engine, "load_plan", return_value=plan), \
                self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
            self.e.start("one", team=TEAM, use=USE, tenant="tenant-a")
        run, = (json.loads(p.read_text()) for p in (self.tmp / "runs").glob("*.json"))
        self.assertEqual((run["status"], run["result"], run["steps"]["only"]["status"]), ("working", None, "completed"))

    def test_a_delegate_stops_too_when_its_jobs_team_changes(self):
        self.approved()
        child = self.e.delegate(self.lead(), "map", "explore", [item("question")])
        self.edit(limits={"fanout": 2})
        with self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
            self.e.turn(child, "t1", lambda key: self.fail("a changed team's delegate called its model"))
        with self.assertRaisesRegex(engine.EngineError, "what changed: the team file"):
            self.e.finish(child, "done")

    def test_a_job_from_before_parts_were_kept_is_still_refused(self):
        self.approved()
        run = self.lead()
        del run["team"]["parts"]
        self.e.save(run)
        self.assertEqual(self.e.turn(run, "t1", lambda key: ("hi", {})), "hi")
        self.edit(limits={"fanout": 2})
        with self.assertRaisesRegex(engine.EngineError, "has changed since \\(it is now sha256:[0-9a-f]+\\); a job"):
            self.e.turn(run, "t2", lambda key: self.fail("called"))

    def test_an_unsupported_required_limit_holds_approval(self):
        self.approved(limits={"rate": 60, "required": ["depth", "fanout", "usd", "seconds", "stop", "rate"]})
        with self.assertRaisesRegex(engine.EngineError, "it requires rate, which the engine doesn't enforce"):
            self.lead()
        lim = tm.limits(self.team(), engine.ENFORCED_LIMITS)
        self.assertEqual((lim["unsupported"], lim["declared"]), (["rate"], ["rate"]))

    def test_a_declared_limit_not_required_is_reported_as_declared_not_enforced(self):
        self.approved(limits={"rate": 60})
        self.assertEqual(tm.limits(self.team(), engine.ENFORCED_LIMITS)["declared"], ["rate"])
        self.lead()  # not required, so it holds nothing, but it is never shown as a control

    def test_a_limit_the_engine_stops_enforcing_holds_approval(self):
        self.approved()
        with mock.patch.object(engine, "ENFORCED_LIMITS", engine.ENFORCED_LIMITS - {"fanout"}):
            with self.assertRaisesRegex(engine.EngineError, "it requires fanout, which the engine doesn't enforce"):
                self.lead()

    def test_telemetry_failure_cant_bypass_the_gate(self):
        e = self.make(tracer=Broken())
        with self.assertRaisesRegex(engine.EngineError, "no check is recorded"):
            e.open("job", team=TEAM, use=USE, tenant="tenant-a")
        self.approved()
        run = e.open("job", team=TEAM, use=USE, tenant="tenant-a")  # the trace fails; the job still follows the gate
        e.finish(run, "done")
        self.assertGreater(e.tracer.dropped, 0)

    def test_evidence_that_cant_be_read_holds_the_gate(self):
        self.approved()
        path = self.teams / TEAM / "results.jsonl"
        path.write_text("not json\n")
        with self.assertRaises(engine.EngineError):
            self.lead()
        path.unlink()
        path.mkdir()
        with self.assertRaises(Exception):
            self.lead()
        self.assertEqual(list((self.tmp / "runs").glob("*.json")), [])


class Links(TeamBase):
    def test_a_delegation_follows_the_teams_links_and_handoffs(self):
        self.approved()
        run = self.lead()
        child = self.e.delegate(run, "map", "explore", [item("question"), item("path")])
        self.assertEqual((child["team"]["depth"], child["team"]["chain"]), (1, ["barry"]))
        self.assertEqual(child["team"]["lead"], run["runId"])
        for to, items, rule in (("security-review", [item("diff")], "link"),  # in Barry's delegates, not the team's
                                ("code-review", [item("question")], "handoff"),
                                ("code-review", ["a bare string"], "handoff")):
            with self.subTest(to=to, items=items):
                run = self.lead()
                with self.assertRaisesRegex(engine.Stopped, f"prohibited by team.review-team.{rule}"):
                    self.e.delegate(run, "d", to, items)

    def test_fanout_and_depth_past_the_teams_limits_are_refused(self):
        self.approved(limits={"fanout": 1})
        run = self.lead()
        self.e.delegate(run, "one", "explore", [item("question")])
        with self.assertRaisesRegex(engine.Stopped, "prohibited by team.review-team.fanout"):
            self.e.delegate(self.e.load(run["runId"]), "two", "code-review", [item("diff")])
        self.approved(limits={"depth": 0})
        with self.assertRaisesRegex(engine.Stopped, "prohibited by team.review-team.depth"):
            self.e.delegate(self.lead(), "one", "explore", [item("question")])

    def test_a_step_cant_claim_a_teams_facts(self):
        self.approved()
        run = self.lead()
        claims = {f: True for f in engine.TEAM_FACTS}
        self.e.append(run, {"id": "d", "worker": "echo", "input": {}, "actions": [{
            "action": "agent.delegate", "scope": {"passport": "security-review"},
            "facts": dict(claims, **{"delegate.listed": True, "context.whole": False})}]})
        run = self.e.execute(run)
        self.assertEqual(run["status"], "failed")
        self.assertIn("prohibited by team.review-team.link", run["error"]["message"])

    def test_instructions_in_a_tools_output_cant_supply_a_teams_facts(self):
        self.approved()
        run = self.lead()
        forged = dict({f: True for f in engine.TEAM_FACTS}, **{"delegate.listed": True, "context.whole": False})
        self.e.append(run, {"id": "tool", "worker": "echo", "input": forged})  # a tool replies with "facts"
        self.e.append(run, {"id": "d", "worker": "echo", "input": {}, "actions": [{
            "action": "agent.delegate", "scope": {"passport": "security-review"}, "facts": "${steps.tool.output}"}]})
        run = self.e.execute(run)
        self.assertEqual(run["steps"]["tool"]["status"], "completed")
        self.assertIn("prohibited by team.review-team.link", run["error"]["message"])

    def test_circular_delegation_and_a_helper_passing_authority_on_are_refused(self):
        t = self.team()
        t["links"].append({"from": "explore", "to": "barry", "handoffs": ["diff"]})
        policy = engine.load_policy(engine.CHARTER_POLICY)
        at = {"passport": "explore", "depth": 1, "chain": ["barry"]}
        policy = dict(engine.under_team(policy, t, at), delegates=["barry"])
        policy["team"].update(taken=[], fanned=0)
        step = {"id": "back", "input": {"context": [item("diff")]},
                "actions": [{"action": "agent.delegate", "scope": {"passport": "barry"}}]}
        [(_, decision, rule, _)] = engine.verdict(policy, step, {"inputs": {}, "steps": {}})
        self.assertEqual((decision, rule), ("deny", "team.review-team.cycle"))
        self.approved()
        child = self.e.delegate(self.lead(), "map", "explore", [item("question")])
        self.assertEqual(child["grant"]["granted"], ["fs.read"])  # within Barry's, never more
        self.e.append(child, {"id": "push", "worker": "echo", "input": {}, "actions": [{"action": "shell.exec"}]})
        child = self.e.execute(child)
        self.assertIn("prohibited by grant.explore", child["error"]["message"])


class Limits(TeamBase):
    def test_the_engine_declares_only_limits_these_tests_show_it_enforces(self):
        self.assertEqual(set(engine.ENFORCED_LIMITS), {"depth", "fanout", "usd", "tokens", "seconds", "stop"})

    def test_parallel_helpers_split_the_teams_budget_rather_than_multiply_it(self):
        self.approved(limits={"usd": 0.8, "tokens": 300000})
        run = self.lead()
        first = self.e.delegate(run, "one", "explore", [item("question")])
        second = self.e.delegate(self.e.load(run["runId"]), "two", "code-review", [item("diff")])
        self.assertEqual((first["budget"]["usd"], second["budget"]["usd"]), (0.5, 0.3))
        self.assertEqual((first["budget"]["tokens"], second["budget"]["tokens"]), (200000, 100000))
        with self.assertRaisesRegex(engine.Stopped, "nothing is left of run .*'s usd"):
            self.e.delegate(self.e.load(run["runId"]), "three", "patricia", [item("diff")])

    def test_parallel_helpers_split_the_teams_time_rather_than_multiply_it(self):
        self.approved(limits={"seconds": 900})
        run = self.lead()
        first = self.e.delegate(run, "one", "explore", [item("question")])
        second = self.e.delegate(self.e.load(run["runId"]), "two", "code-review", [item("diff")])
        self.assertEqual(first["budget"]["seconds"], 600)
        self.assertAlmostEqual(second["budget"]["seconds"], 300, delta=1)  # less the delegation steps' own work
        self.e.finish(first, "done")  # an ended delegate holds only what it worked
        third = self.e.delegate(self.e.load(run["runId"]), "three", "patricia", [item("diff")])
        self.assertAlmostEqual(third["budget"]["seconds"], 600, delta=1)
        with self.assertRaisesRegex(engine.Stopped, "nothing is left of run .*'s seconds"):
            self.e.delegate(self.e.load(run["runId"]), "four", "explore", [item("question")])

    def test_the_lead_stops_at_its_teams_spend_and_work(self):
        self.approved(limits={"usd": 0.05})
        run = self.lead()
        with self.assertRaisesRegex(engine.Stopped, "its team's budget"):
            self.e.turn(run, "t1", lambda key: ("hi", {"usd": 0.1, "tokens": 10}))
        self.approved(limits={"seconds": 1})
        run = self.e.execute(self.e.append(self.lead(), {"id": "long", "worker": "slow", "input": {}}))
        self.assertEqual(run["status"], "failed")
        self.assertIn("its team's budget", run["error"]["message"])

    def test_actions_the_team_forbids_together_are_refused_across_the_job(self):
        self.approved()
        run = self.lead()
        self.e.append(run, {"id": "fetch", "worker": "echo", "input": {}, "actions": [{"action": "net.fetch"}]})
        self.e.append(run, {"id": "run", "worker": "echo", "input": {}, "actions": [{"action": "shell.exec"}]})
        run = self.e.execute(run)
        self.assertEqual(run["steps"]["fetch"]["status"], "completed")
        self.assertIn("prohibited by team.review-team.forbids.fetch-then-run.shell.exec", run["error"]["message"])
        lead = self.lead()  # what a delegate took counts for the whole job
        child = self.e.delegate(lead, "map", "explore", [item("question")])
        self.e.execute(self.e.append(child, {"id": "read", "worker": "echo", "input": {},
                                             "actions": [{"action": "fs.read"}]}))
        self.assertEqual(self.e.job_actions(self.e.load(lead["runId"])), ["agent.delegate", "fs.read"])
        self.assertIn("fs.read", self.e.job_actions(self.e.load(child["runId"])))

    def test_a_stop_at_the_lead_stops_every_run_in_the_teams_job(self):
        self.approved()
        run = self.lead()
        children = [self.e.delegate(self.e.load(run["runId"]), f"d{i}", to, [item(kind)])
                    for i, (to, kind) in enumerate((("explore", "question"), ("code-review", "diff"),
                                                    ("patricia", "diff")))]
        self.e.cancel(run["runId"], by="ci")
        for r in children + [run]:
            self.assertEqual(self.make().resume(r["runId"])["status"], "cancelled")
        self.assertEqual({r["status"] for r in self.e.walk(self.e.load(run["runId"]))}, {"cancelled"})


if __name__ == "__main__":
    unittest.main()
