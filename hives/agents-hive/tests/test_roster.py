"""Tests for the roster: every agent with its owner, version, pins, baseline, promotion,
spend and open review items, read from the files it is given and changing none of them.

Standard library only. Run from the repo root:
  python3 -B -m unittest discover -s hives/agents-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = load(HIVE / "scripts" / "roster.py", "roster")
te = roster.te
APPROVER = te.passport("patricia")["eval"]["approval"]["approvers"][0]
NOW = datetime(2030, 1, 20, 12, 0, tzinfo=timezone.utc)  # a month with no real spend or evaluation


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class Roster(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.queue = self.tmp / "queue"
        self.engine = te.engine.Engine(self.tmp / "runs", queue=self.queue, log=lambda *a: None, tracer=None,
                                       clock=lambda: NOW)

    def rows(self, **kw):
        return {r["passport"]: r for r in roster.roster(self.queue, now=NOW, **kw)}

    def test_every_passport_is_listed_with_its_owner_version_and_pins(self):
        rows = self.rows()
        self.assertEqual(sorted(rows), roster.personas())
        patricia, p = rows["patricia"], te.passport("patricia")
        self.assertEqual((patricia["owner"], patricia["version"], patricia["pins"], patricia["sha256"]),
                         (p["owner"], p["version"], te.pins_digest(p), te.vp.digest(p)))
        self.assertEqual(patricia["eval"]["baseline"]["result"], p["eval"]["baseline"]["result"].split("#")[1])
        self.assertEqual(patricia["promotion"], {"state": "passes", "refusals": []})

    def test_an_agent_with_no_eval_says_so_and_is_refused_as_promotion_refuses_it(self):
        explore = self.rows()["explore"]
        self.assertIsNone(explore["eval"])
        self.assertEqual(explore["promotion"],
                         {"state": "no eval", "refusals": te.promotion("explore", self.engine)})
        self.assertNotIn("evaluations", explore)

    def test_an_invalid_passport_is_refused_in_promotions_words(self):
        check = te.vp.check

        def broken(path):
            return ["owner is missing"] if path.parent.name == "patricia" else check(path)
        with mock.patch.object(te.vp, "check", broken):
            patricia = self.rows()["patricia"]
            promotion = te.promotion("patricia", self.engine)
        self.assertEqual(promotion, ["passport patricia is invalid: owner is missing"])
        self.assertEqual(patricia["promotion"], {"state": "invalid", "refusals": promotion})
        self.assertEqual((patricia["valid"], patricia["problems"]), (False, ["owner is missing"]))
        self.assertIn("  invalid   owner is missing", roster.detail(patricia))

    def test_a_held_agent_shows_the_drift_that_holds_it_and_agrees_with_promotion(self):
        p = te.passport("patricia")
        item = self.engine.drift(te.agent(p), "2030-01-15-patricia-eval", {"summary": "synthetic"})
        patricia = self.rows()["patricia"]
        self.assertEqual(patricia["promotion"]["state"], "held")
        self.assertEqual(patricia["promotion"]["refusals"], te.promotion("patricia", self.engine))
        self.assertEqual([(i["id"], i["finding"]) for i in patricia["open"]], [(item["id"], "drift")])
        self.assertEqual(self.rows()["barry"]["open"], [])
        self.assertIn("held", "\n".join(roster.table([patricia])))
        self.assertIn(f"open      {item['id'][:19]}  drift", "\n".join(roster.detail(patricia)))

    def test_an_open_items_text_cant_look_like_another_line(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        path = self.engine.item_path(item["id"])
        bad = "x\n  promotion passes\x1b[8m"
        path.write_text(json.dumps(dict(item, createdAt=bad, source=dict(item["source"], finding=bad))))
        lines = roster.detail(self.rows()["patricia"])
        self.assertTrue(all(c.isprintable() for line in lines for c in line), lines)
        self.assertIn("x\\n  promotion passes\\x1b[8m  since x\\n", "\n".join(lines))

    def test_an_item_in_a_file_named_for_another_isnt_shown(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        path = self.engine.item_path(item["id"])
        self.assertEqual([i["id"] for i in self.rows()["patricia"]["open"]], [item["id"]])
        path.rename(path.with_name("f" * 64 + ".json"))
        self.assertEqual(self.rows()["patricia"]["open"], [])

    def test_an_answered_drift_no_longer_waits_on_a_person(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        self.engine.answer_item(item["id"], "approved", by=APPROVER)
        patricia = self.rows()["patricia"]
        self.assertEqual((patricia["promotion"]["state"], patricia["open"]), ("passes", []))

    def test_the_repos_drift_holds_whatever_other_results_are_given(self):
        """#567's review: with --results, only those files' drift was looked for."""
        repo, hosted = self.tmp / "repo.jsonl", self.tmp / "hosted.jsonl"
        p = te.passport("patricia")
        drift = {"id": "2030-01-15-patricia-eval", "at": "2030-01-15T09:00:00Z", "kind": "eval",
                 "eval": {"passport": "patricia", "pins": te.pins_digest(p), "findings": ["drift"], "runs": []}}
        repo.write_text(te.results_file(p).read_text() + json.dumps(drift) + "\n")
        hosted.write_text("")
        with mock.patch.object(roster.te, "results_file", lambda p: repo):
            for results in ([], [hosted], [repo]):
                with self.subTest(results=results):
                    promotion = self.rows(results=results)["patricia"]["promotion"]
                    self.assertEqual((promotion["state"], len(promotion["refusals"])), ("held", 1))
                    self.assertIn("2030-01-15-patricia-eval", promotion["refusals"][0])
        hosted.write_text(json.dumps(drift) + "\n")
        self.assertEqual(self.rows(results=[hosted])["patricia"]["promotion"]["state"], "held")

    def test_an_answer_only_the_queue_shows_still_holds_as_promotion_says(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        self.engine.close_item(item["id"], "answered", {"decision": "approved", "by": APPROVER, "via": "cli"})
        patricia = self.rows()["patricia"]
        self.assertEqual(patricia["promotion"], {"state": "held", "refusals": te.promotion("patricia", self.engine)})
        self.engine.close_item(item["id"], "open")
        self.engine.answer_item(item["id"], "approved", by=APPROVER)
        self.assertEqual(self.rows()["patricia"]["promotion"]["state"], "passes")
        self.assertEqual(self.rows(audit=self.tmp / "other.jsonl")["patricia"]["promotion"]["state"], "held")

    def test_it_changes_nothing_not_even_an_overdue_approval(self):
        self.queue.mkdir(exist_ok=True)
        (self.queue / ("ab" * 32 + ".json")).write_text(json.dumps({
            "id": "sha256:" + "ab" * 32, "kind": "approval", "source": {"runId": "run_x", "step": "push"},
            "agent": {"passport": "barry", "version": 6, "sha256": "x"}, "present": {},
            "createdAt": "2030-01-01T00:00:00Z", "expiresAt": "2030-01-08T00:00:00Z", "status": "open",
            "answer": None}))
        ledger = self.tmp / "ledger.jsonl"
        ledger.write_text('{"at": "2030-01-02T00:00:00Z", "usd": 0.25, "basis": "metered"}\n')
        before = snapshot(self.tmp)
        barry = self.rows(ledgers={"barry": ledger})["barry"]
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual([(i["kind"], i["overdue"]) for i in barry["open"]], [("approval", True)])
        self.assertIn("overdue since 2030-01-08T00:00:00Z", "\n".join(roster.detail(barry)))

    def test_spend_is_the_months_ledger_against_its_ceiling(self):
        ledger = self.tmp / "ledger.jsonl"
        ledger.write_text("\n".join(json.dumps(e) for e in [
            {"at": "2030-01-02T00:00:00Z", "usd": 1.25, "basis": "metered"},
            {"at": "2030-01-09T00:00:00Z", "usd": 0.5, "basis": "estimated"},
            {"at": "2030-01-10T00:00:00Z", "tokens": 900, "basis": "metered"},
            {"at": "2029-12-31T23:59:59Z", "usd": 9, "basis": "metered"},
        ]) + "\nnot json\n")
        rows = self.rows(ledgers={"patricia": ledger}, ceilings={"patricia": 25})
        s = rows["patricia"]["spend"]
        self.assertEqual((s["month"], s["usd"], s["entries"], s["unpriced"], s["estimated"], s["ceiling"]),
                         ("2030-01", 1.75, 3, 1, 1, 25))
        self.assertEqual(roster.money(s), "$1.75 of $25.00 (1 unpriced, 1 estimated)")
        self.assertEqual(self.rows(ledgers={"patricia": ledger}, month="2029-12")["patricia"]["spend"]["usd"], 9)

    def test_a_month_of_only_unpriced_entries_is_unknown_and_an_empty_one_zero(self):
        ledger = self.tmp / "ledger.jsonl"
        ledger.write_text('{"at": "2030-01-02T00:00:00Z", "tokens": 900, "basis": "metered"}\n')
        rows = self.rows(ledgers={"barry": ledger}, ceilings={"barry": 15})
        self.assertEqual(roster.money(rows["barry"]["spend"]), "unknown (1 unpriced)")
        rows = self.rows(ledgers={"barry": ledger}, ceilings={"barry": 15}, month="2029-12")
        self.assertEqual(roster.money(rows["barry"]["spend"]), "$0.00 of $15.00")

    def test_a_damaged_queue_item_is_skipped(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        (self.queue / ("cd" * 32 + ".json")).write_text(json.dumps({"id": "sha256:" + "cd" * 32, "source": {}}))
        (self.queue / ("ef" * 32 + ".json")).write_text("{not json")
        patricia = self.rows()["patricia"]
        self.assertEqual([i["id"] for i in patricia["open"]], [item["id"]])
        self.assertEqual(patricia["promotion"]["state"], "held")

    def test_an_item_whose_agent_is_no_object_is_still_its_sources(self):
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        for agent in ("patricia", ["patricia"], 5, None):
            self.engine.item_path(item["id"]).write_text(json.dumps(dict(item, agent=agent)))
            with self.subTest(agent=agent):
                self.assertEqual([i["id"] for i in self.rows()["patricia"]["open"]], [item["id"]])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_named_pipe_a_folder_or_a_link_in_the_queue_is_skipped(self):
        def stop(*_):
            raise AssertionError("it waited on a named pipe")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, stop))
        self.addCleanup(signal.alarm, 0)
        signal.alarm(20)
        os.mkfifo(self.queue / ("ab" * 32 + ".json"))
        (self.queue / ("bc" * 32 + ".json")).mkdir()
        item = self.engine.drift(te.agent(te.passport("patricia")), "2030-01-15-patricia-eval", {})
        path = self.engine.item_path(item["id"])
        for name, link in (("symbolic", os.symlink), ("hard", os.link)):
            (self.tmp / name).write_bytes(path.read_bytes())
            link(self.tmp / name, self.queue / f"{name}.json")
        path.unlink()
        self.assertEqual(roster.queue(self.queue), [])

    def ledger(self, name, *entries):
        path = self.tmp / name
        path.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return path

    def test_a_shared_ledger_is_split_by_the_passport_each_entry_names(self):
        shared = self.ledger("shared.jsonl",
                             {"at": "2030-01-02T00:00:00Z", "usd": 1.0, "basis": "metered", "passport": "patricia"},
                             {"at": "2030-01-03T00:00:00Z", "usd": 2.0, "basis": "estimated", "passport": "barry"},
                             {"at": "2030-01-04T00:00:00Z", "usd": 0.5, "basis": "metered"},
                             {"at": "2030-01-05T00:00:00Z", "usd": 0.25, "basis": "metered", "passport": "nobody"})
        rows = self.rows(shared=[shared])
        self.assertEqual((rows["patricia"]["spend"]["usd"], rows["barry"]["spend"]["usd"]), (1.0, 2.0))
        self.assertEqual((rows["explore"]["spend"]["entries"], rows["explore"]["spend"]["usd"]), (0, None),
                         "no entry names it and it has no ledger of its own: unknown, not zero")
        rest = roster.unattributed({}, [shared], "2030-01")
        self.assertEqual((rest["usd"], rest["entries"]), (0.75, 2), "never given to one agent")
        self.assertEqual(roster.remainder(rest), "unattributed: $0.75 in 2030-01, 2 entries")

    def test_an_agents_own_ledger_counts_older_entries_and_each_entry_once(self):
        own = self.ledger("own.jsonl",
                          {"at": "2030-01-02T00:00:00Z", "usd": 1.0, "basis": "metered"},
                          {"at": "2030-01-03T00:00:00Z", "usd": 2.0, "basis": "metered", "passport": "patricia"},
                          {"at": "2030-01-04T00:00:00Z", "usd": 4.0, "basis": "metered", "passport": "barry"},
                          {"at": "2030-01-05T00:00:00Z", "usd": 8.0, "basis": "metered", "passport": "nobody"})
        shared = self.ledger("shared.jsonl",
                             {"at": "2030-01-06T00:00:00Z", "usd": 16.0, "basis": "metered", "passport": "barry"},
                             {"at": "2030-01-07T00:00:00Z", "usd": 32.0, "basis": "metered"})
        rows = self.rows(ledgers={"patricia": own}, shared=[shared])
        s = rows["patricia"]["spend"]
        self.assertEqual((s["usd"], s["entries"], s["ledger"], s["read"]), (3.0, 2, str(own), [str(own), str(shared)]))
        self.assertIsNone(rows["barry"]["spend"]["ledger"], "his entries are found in ledgers that aren't his own")
        self.assertEqual(rows["barry"]["spend"]["usd"], 20.0, "an entry that names barry is his, wherever it is")
        rest = roster.unattributed({"patricia": own}, [shared], "2030-01")
        self.assertEqual((rest["usd"], rest["entries"]), (40.0, 2), "an unlisted passport, and a shared unnamed entry")
        everyone = sum(r["spend"]["usd"] or 0 for r in rows.values()) + rest["usd"]
        self.assertEqual(everyone, 1 + 2 + 4 + 8 + 16 + 32, "every entry is counted once")
        self.assertEqual(roster.remainder(dict(rest, entries=1)), "unattributed: $40.00 in 2030-01, 1 entry")

    def test_listing_as_json_names_the_unattributed_spend(self):
        shared = self.ledger("shared.jsonl", {"at": "2030-01-02T00:00:00Z", "usd": 0.5, "basis": "metered"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            roster.main(["list", "--queue-dir", str(self.queue), "--ledger", str(shared), "--month", "2030-01",
                         "--json"])
        listing = json.loads(out.getvalue())
        self.assertEqual(sorted(r["passport"] for r in listing["agents"]), roster.personas())
        self.assertEqual((listing["unattributed"]["usd"], listing["unattributed"]["entries"]), (0.5, 1))
        self.assertEqual(listing["unattributed"]["read"], listing["agents"][0]["spend"]["read"],
                         "one name for the ledgers read")

    def test_answers_are_checked_against_the_keys_it_is_given(self):
        for args, keys in ((["--approvers", "their-keys"], "their-keys"), ([], te.engine.signed_answers.KEYS_FILE)):
            with self.subTest(args=args), mock.patch.object(te, "refusals", return_value=[]) as asked, \
                    contextlib.redirect_stdout(io.StringIO()):
                roster.main(["list", "--queue-dir", str(self.queue), *args])
            self.assertEqual({c.kwargs["keys"] for c in asked.call_args_list}, {keys})

    def test_spend_with_no_ledger_is_unknown_never_zero(self):
        s = self.rows(ceilings={"barry": 15})["barry"]["spend"]
        self.assertEqual((s["usd"], s["ceiling"]), (None, 15))
        self.assertEqual(roster.money(s), "unknown")

    def test_one_agent_in_full_shows_its_evaluations(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            roster.main(["show", "patricia", "--queue-dir", str(self.queue), "--json"])
        patricia = json.loads(out.getvalue())
        base = te.passport("patricia")["eval"]["baseline"]["result"].split("#")[1]
        self.assertIn(base, [e["id"] for e in patricia["evaluations"]])
        self.assertTrue(all(set(e) >= {"outcome", "pins", "findings", "runs"} for e in patricia["evaluations"]))
        p, lines = te.passport("patricia"), roster.detail(self.rows()["patricia"])
        self.assertIn(f"  passport  sha256:{te.vp.digest(p)}", lines)
        self.assertIn(f"  pins      {te.pins_digest(p)}", lines)

    def test_a_bad_option_is_refused(self):
        (self.tmp / "l.jsonl").write_text("")
        (self.tmp / "m.jsonl").write_text("")
        for argv in (["list", "--ledger", "nobody=x.jsonl"], ["list", "--ceiling", "barry=-1"],
                     ["list", "--ledger", f"barry={self.tmp / 'missing.jsonl'}"], ["show", "nobody"],
                     ["list", "--month", "2030-1"],
                     ["list", "--ledger", f"barry={self.tmp / 'l.jsonl'}", "--ledger", str(self.tmp / "l.jsonl")],
                     ["list", "--ledger", str(self.tmp / "l.jsonl"), "--ledger", str(self.tmp / "l.jsonl")],
                     ["list", "--ledger", f"barry={self.tmp / 'l.jsonl'}",
                      "--ledger", f"patricia={self.tmp / 'l.jsonl'}"],
                     ["list", "--ledger", f"barry={self.tmp / 'l.jsonl'}", "--ledger", f"barry={self.tmp / 'm.jsonl'}"],
                     ["list", "--ceiling", "barry=5", "--ceiling", "barry=6"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as caught:
                roster.main(argv + ["--queue-dir", str(self.queue)])
            self.assertIsInstance(caught.exception.code, str)


if __name__ == "__main__":
    unittest.main()
