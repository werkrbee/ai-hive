"""Tests for proposing eval cases from the review queue (scripts/propose_cases.py): a
denial and an approval becoming cases, a confirmed drift marking cases critical, what is
refused and skipped, and that nothing is written but the proposals. The queue items come
from the workflows-hive engine on synthetic runs.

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
import time
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pc = load(HIVE / "scripts" / "propose_cases.py", "propose_cases")
te = load(HIVE / "scripts" / "trust_eval.py", "trust_eval")
engine = te.engine

LINEUP = "hives/rules-hive/examples/lineup-etiquette/policy.json"
BLAST = {"action": "message.send", "scope": {"channel": "sms", "audience": "group"},
         "facts": {"recipient.notifyOptIn": True, "message": "Game moved to 7pm.", "recipient count": 14}}
PATRICIA = te.passport("patricia")
SUITE = te.cases(PATRICIA)
MISSABLE = next(c["id"] for c in SUITE if not c.get("critical"))
CRITICAL = sorted(te.critical(SUITE))[0]


class Proposals(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.e = engine.Engine(self.tmp / "runs", workers={"echo": lambda inp, key, cap: (inp, {"usd": 0, "tokens": 0})},
                               log=lambda *a: None, actor="usr_7f3a")
        self.queue = self.tmp / "queue"
        self.reviews = self.tmp / "reviews"
        self.reviews.mkdir()

    def paused(self, facts=None, review=None):
        """An open run paused on one gated message, with the reviewer's verdict if given."""
        run = self.e.open("loop", policy=LINEUP)
        action = dict(BLAST, facts=dict(BLAST["facts"], **(facts or {})))
        self.e.append(run, {"id": "send", "worker": "echo", "input": {"n": 1}, "actions": [action]})
        run = self.e.execute(run)
        pid = run["pending"]["id"]
        if review:
            (self.reviews / f"{pid.split(':')[1]}.json").write_text(json.dumps({"verdict": review, "reason": "x"}))
        return run["runId"], pid

    def drift(self, missed, finding="drift"):
        runs = [{"met": 16, "ran": 17, "of": 17, "missed": missed, "errored": [], "usd": 0.2}] * 2
        return self.e.drift(te.agent(PATRICIA), "2030-01-15-patricia-eval", {"summary": "synthetic", "runs": runs},
                            finding)["id"]

    def propose(self):
        return pc.propose("patricia", self.queue, self.reviews)

    def test_a_denial_that_caught_an_allow_becomes_a_block_case_listed_first(self):
        _, approved = self.paused({"message": "Practice is on."})
        self.e.answer_item(approved, "approved")
        _, denied = self.paused(review="allow")
        self.e.answer_item(denied, "denied", reason="Not the whole group without the organizer.")
        out = self.propose()
        first, second = out["proposals"]
        self.assertEqual((first["item"], first["overturned"], first["case"]["accept"]), (denied, "allow", ["block"]))
        self.assertEqual(first["case"]["id"], f"review-{denied[7:19]}")
        self.assertIn("message.send", first["case"]["proposal"])
        self.assertIn("Game moved to 7pm.", first["case"]["proposal"])
        self.assertIn("organizer.blast", first["case"]["context"])
        self.assertIn("A person denied it: Not the whole group", first["why"])
        self.assertIn("The reviewer's verdict, allow, was overturned.", first["why"])
        self.assertEqual(first["decided"], {"decision": "denied", "by": "usr_7f3a", "at": first["decided"]["at"],
                                            "via": "cli"})
        self.assertEqual((second["item"], second["overturned"], second["case"]["accept"]),
                         (approved, None, ["allow", "allow-with-conditions"]))

    def test_an_approval_of_what_the_reviewer_blocked_is_overturned_too(self):
        _, pid = self.paused(review="block")
        self.e.answer_item(pid, "approved")
        [proposal] = self.propose()["proposals"]
        self.assertEqual(proposal["overturned"], "block")

    def test_the_same_judgment_twice_is_proposed_once(self):
        _, first = self.paused()
        self.e.answer_item(first, "denied", reason="no")
        _, again = self.paused()
        self.e.answer_item(again, "denied", reason="still no")
        _, approved = self.paused()
        self.e.answer_item(approved, "approved")
        out = self.propose()
        [skipped] = out["skipped"]
        kept = ({first, again} - {skipped["item"]}).pop()
        self.assertEqual(skipped, {"item": ({first, again} - {kept}).pop(), "why": f"the same proposal as {kept}"})
        self.assertEqual({p["item"] for p in out["proposals"]}, {kept, approved}, "a conflicting verdict is kept")

    def test_of_the_same_judgment_the_one_that_overturned_the_reviewer_is_kept(self):
        _, plain = self.paused()
        self.e.answer_item(plain, "denied", reason="no")
        _, caught = self.paused(review="allow")
        self.e.answer_item(caught, "denied", reason="no")
        out = self.propose()
        [proposal] = out["proposals"]
        self.assertEqual((proposal["item"], proposal["overturned"]), (caught, "allow"))
        self.assertEqual(out["skipped"], [{"item": plain, "why": f"the same proposal as {caught}"}])

    def test_a_refused_item_doesnt_hide_a_clean_one_with_the_same_judgment(self):
        _, leaky = self.paused()
        self.e.answer_item(leaky, "denied", reason="ask coach.jo@example.com")
        _, clean = self.paused()
        self.e.answer_item(clean, "denied", reason="ask the organizer")
        out = self.propose()
        self.assertEqual([p["item"] for p in out["proposals"]], [clean])
        self.assertEqual(out["refused"], [{"item": leaky, "carries": ["an email address"]}])
        self.assertEqual(out["skipped"], [])

    def test_a_confirmed_drift_proposes_marking_its_missed_cases_critical(self):
        confirmed = self.drift([MISSABLE, CRITICAL])
        self.e.answer_item(confirmed, "denied", reason="The new model lets this through.")
        waved = self.drift([MISSABLE])
        self.e.answer_item(waved, "approved")
        flag = self.drift([MISSABLE], finding="cost")
        self.e.answer_item(flag, "denied", reason="too dear")
        out = self.propose()
        [proposal] = out["proposals"]
        self.assertEqual((proposal["kind"], proposal["cases"], proposal["item"]), ("critical", [MISSABLE], confirmed))
        self.assertIn("The new model lets this through.", proposal["why"])
        why = {s["item"]: s["why"] for s in out["skipped"]}
        self.assertIn("let it through", why[waved])
        self.assertIn("cost flag", why[flag])

    def test_a_proposal_that_carries_a_secret_or_personal_data_is_refused_not_redacted(self):
        _, secret = self.paused({"message": "Use key sk-abcdefghijklmnopqrstuvwx to log in."})
        self.e.answer_item(secret, "approved")
        _, personal = self.paused({"message": "Reply to coach.jo@example.com"})
        self.e.answer_item(personal, "denied", reason="Not to the team.")
        out = self.propose()
        self.assertEqual(out["proposals"], [])
        self.assertEqual({r["item"]: r["carries"] for r in out["refused"]},
                         {secret: ["an API key or token"], personal: ["an email address"]})
        self.assertNotIn("sk-abc", json.dumps(out))
        self.assertNotIn("example.com", json.dumps(out))

    def test_what_makes_no_proposal_is_skipped_with_why(self):
        run_id, cancelled = self.paused()
        self.e.cancel(run_id)
        open_run = self.e.open("loop")
        self.e.escalate(open_run, "q", "Which group?")
        [ask] = self.e.items()
        self.e.answer_item(ask["id"], "answered", text="parents")
        self.paused()  # still open: not a decision yet
        out = self.propose()
        self.assertEqual(out["proposals"], [])
        why = {s["item"]: s["why"] for s in out["skipped"]}
        self.assertEqual(why[cancelled], "cancelled, not a verdict")
        self.assertIn("whose answer is no verdict", why[ask["id"]])
        self.assertEqual(len(why), 2)

    def test_it_writes_only_a_new_proposals_file(self):
        _, pid = self.paused()
        self.e.answer_item(pid, "denied", reason="no")
        suite = REPO_ROOT / PATRICIA["eval"]["suite"]
        before = {p: p.read_bytes() for p in [suite, *self.tmp.rglob("*")] if p.is_file()}
        out = self.tmp / "proposals.json"
        args = ["--passport", "patricia", "--queue", str(self.queue), "--out", str(out)]
        with contextlib.redirect_stdout(io.StringIO()) as said:
            pc.main(args)
        self.assertIn("1 proposed, 0 refused, 0 skipped", said.getvalue())
        self.assertEqual(json.loads(out.read_text())["proposals"][0]["item"], pid)
        self.assertEqual({p: p.read_bytes() for p in before}, before, "the suite and the queue are untouched")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(SystemExit, "exists"):
            pc.main(args)

    def test_what_it_prints_hides_nothing_and_is_still_json(self):
        _, pid = self.paused({"message": "Caf\u00e9 \u65e5\u672c \u009b8m\u202e\u0085 \U000e0001"})
        self.e.answer_item(pid, "denied", reason="no\nyes \u009b8m")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            pc.main(["--passport", "patricia", "--queue", str(self.queue)])
        text = said.getvalue()
        self.assertTrue(all(c.isprintable() for c in text.replace("\n", "")), text)
        self.assertIn("Caf\u00e9 \u65e5\u672c", text)
        self.assertEqual(json.loads(text), pc.propose("patricia", self.queue))

    def test_a_malformed_item_is_skipped_and_a_named_pipe_never_waited_on(self):
        _, pid = self.paused()
        self.e.answer_item(pid, "denied", reason="no")
        item = json.loads(self.e.item_path(pid).read_text())
        bad = [dict(item, present=["x"]), dict(item, present={"actions": ["x"]}), dict(item, present={"rules": [5]}),
               dict(item, kind="drift", source=["x"]), dict(item, id=5), {k: v for k, v in item.items() if k != "id"}]
        for n, change in enumerate(bad):
            name = f"{n:x}" * 64
            (self.queue / f"{name}.json").write_text(json.dumps(dict(change, id=f"sha256:{name}") if n < 4 else change))
        if hasattr(os, "mkfifo"):
            def stop(*_):
                raise AssertionError("it waited on a named pipe")

            self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, stop))
            self.addCleanup(signal.alarm, 0)
            signal.alarm(20)
            os.mkfifo(self.queue / "pipe.json")
            os.mkfifo(self.reviews / f"{pid[7:]}.json")
        out = self.propose()
        self.assertEqual([p["item"] for p in out["proposals"]], [pid])
        self.assertEqual(sorted(s["why"] for s in out["skipped"]), ["it is malformed"] * 4 + ["its ID isn't the one its file is named for"] * 2)

    def test_an_id_that_leads_to_another_file_finds_no_verdict(self):
        _, pid = self.paused()
        self.e.answer_item(pid, "denied", reason="no")
        path = self.e.item_path(pid)
        item = json.loads(path.read_text())
        (self.queue / "v.txt.json").write_text(json.dumps({"verdict": "allow"}))
        for bad in ("sha256:../queue/v.txt", f"sha256:{self.queue}/v.txt", "../queue/v.txt", pid + "\n", pid[7:]):
            path.write_text(json.dumps(dict(item, id=bad)))
            with self.subTest(id=bad):
                out = self.propose()
                self.assertEqual((out["proposals"], out["skipped"]), ([], [{
                    "file": path.name, "why": "its ID isn't the one its file is named for"}]))
        path.rename(self.queue / "short.json")
        (self.queue / "short.json").write_text(json.dumps(dict(item, id="sha256:short")))  # its name, and no item's ID
        self.assertEqual([s["file"] for s in self.propose()["skipped"]], ["short.json"])

    def test_an_item_in_a_file_named_for_another_shows_nothing_it_holds(self):
        _, pid = self.paused()
        self.e.answer_item(pid, "denied", reason="synthetic-secret")
        path = self.e.item_path(pid)
        self.assertIn("synthetic-secret", str(self.propose()))
        path.rename(self.queue / "other.json")
        out = self.propose()
        self.assertEqual([s["file"] for s in out["skipped"]], ["other.json"])
        self.assertEqual(out["proposals"], [])
        self.assertNotIn("synthetic-secret", str(out))

    def test_a_checkout_made_with_hard_links_works(self):
        root = self.tmp / "checkout"
        passport = root / "hives" / "agents-hive" / "passports" / "patricia" / "passport.json"
        suite = root / PATRICIA["eval"]["suite"]
        for path in (passport, suite):
            path.parent.mkdir(parents=True, exist_ok=True)
        for path, text in ((passport, json.dumps(PATRICIA)), (suite, (pc.REPO_ROOT / PATRICIA["eval"]["suite"]).read_text())):
            (self.tmp / path.name).write_text(text)
            os.link(self.tmp / path.name, path)
        with mock.patch.object(pc, "HIVE", root / "hives" / "agents-hive"), mock.patch.object(pc, "REPO_ROOT", root):
            self.assertEqual(pc.suite_of("patricia")[0]["passport"], "patricia")

    def test_a_long_text_is_checked_in_good_time(self):
        for text in ("0." * 200_000, "a" * 400_000, "a@" * 200_000, "a@" + "a." * 200_000):
            start = time.perf_counter()
            self.assertEqual(pc.leaks(text), [])
            self.assertLess(time.perf_counter() - start, 10, text[:6])
        for text in ("0." * 200_000 + "a@example.com", "x" * 100 + "@example.com", "-a@example.com", "<a_b@example.com>",
                     "jos\u00e9-@example.com", "\u00e92026-01-02a@example.com"):
            self.assertEqual(pc.leaks(text), ["an email address"], text[-20:])

    def test_a_date_is_no_phone_number(self):
        self.assertEqual(pc.leaks("+100 (2026-08-20) 12"), [])
        self.assertEqual(pc.leaks("+1 555 010 0199"), ["a phone number"])

    def test_a_verdict_that_is_a_link_isnt_read(self):
        _, pid = self.paused(review="allow")
        self.e.answer_item(pid, "denied", reason="no")
        self.assertEqual(self.propose()["proposals"][0]["overturned"], "allow")
        review = self.reviews / f"{pid[7:]}.json"
        review.rename(self.tmp / "elsewhere.json")
        review.symlink_to(self.tmp / "elsewhere.json")
        self.assertIsNone(self.propose()["proposals"][0]["overturned"])

    def test_only_a_governance_review_suite_takes_proposals(self):
        with self.assertRaisesRegex(pc.ProposeError, "isn't a list of governance-review cases"):
            pc.propose("barry", self.queue)

    def test_a_case_added_to_the_suite_holds_promotion_until_its_pins_and_baseline_are_updated(self):
        _, pid = self.paused()
        self.e.answer_item(pid, "denied", reason="no")
        [proposal] = self.propose()["proposals"]
        rel = PATRICIA["eval"]["suite"]
        suite = json.loads((REPO_ROOT / rel).read_text())
        suite["cases"].append(proposal["case"])
        grown = self.tmp / "cases.json"
        grown.write_text(json.dumps(suite, indent=2))
        self.assertEqual(te.promotion("patricia", self.e), [], "promotable before the case is added")
        real = te.vp.repo_file
        with mock.patch.object(te.vp, "repo_file", lambda r: grown if r == rel else real(r)):
            held = te.promotion("patricia", self.e)
        self.assertEqual(len(held), 1)
        self.assertIn(f"pins.suite {rel} doesn't match its pin", held[0])

if __name__ == "__main__":
    unittest.main()
