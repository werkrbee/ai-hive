"""Tests for scripts/quality.py: what a quality evaluation records, how practice and
held-out tasks are kept apart, the trust boundary it can honestly claim, how people
calibrate its judge, what holds its use back, and the plain report.

Offline, with synthetic copies of the repo's evaluation and passports and a deterministic
stub judge. The protection tested here is simulated: tamper evidence, not access control.

Run from the repo root: python3 -m unittest discover -s hives/agents-hive/tests
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HIVE = Path(__file__).resolve().parent.parent
REPO_ROOT = HIVE.parent.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qm = load(HIVE / "scripts" / "quality.py", "quality")
engine = qm.engine_module()
audit = load(REPO_ROOT / "hives" / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")
keys = load(REPO_ROOT / "hives" / "workflows-hive" / "tests" / "synthetic_keys.py", "synthetic_keys")
signals = load(REPO_ROOT / "hives" / "observability-hive" / "scripts" / "check_signals.py", "check_signals")
NAME = "brief-usefulness"
OWNER, MAINTAINER = "usr_example_owner", "usr_example_maintainer"
USE = "Barry's decision briefs go to product owners without a second researcher"


# Schemas the judge's scripts read as they load that decide nothing about a quality result.
# A file the judge starts to load belongs in qm.JUDGE unless a reviewer can say why not here.
DECIDES_NOTHING = {
    "hives/agents-hive/schema/team.schema.json": "the shape of a team, which no quality result has",
    "hives/rules-hive/schema/approval-policy.schema.json": "the shape of a policy, for a run's steps",
    "hives/observability-hive/schema/signal.schema.json": "the shape of telemetry",
    "hives/observability-hive/schema/conventions.json": "the names telemetry uses",
    "hives/observability-hive/schema/export-policy.json": "what telemetry may be exported, read when it is on",
}
# Evaluates, asks for and checks a use, and prints every file under the repo that was opened.
TRACE = '''
import importlib.util, json, os, sys
root, tmp = os.path.realpath(sys.argv[1]), sys.argv[2]
seen = set()
def opened(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.path.realpath(os.fsdecode(args[0]))
        if path.startswith(root + os.sep):
            seen.add(os.path.relpath(path, root).replace(os.sep, "/"))
sys.addaudithook(opened)
spec = importlib.util.spec_from_file_location("quality", root + "/hives/agents-hive/scripts/quality.py")
qm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qm)
q = qm.load_quality(sys.argv[3])
qm.Judge(q).evaluate({})
cfg = "sha256:" + "0" * 64
e = qm.engine_module().Engine(tmp + "/runs", log=lambda *a: None)
asked = e.quality_request(q, cfg, "a use", {"approval": qm.presented(q)})
e.answer_item(asked["id"], "approved", by=q["roles"]["adopter"][0])
qm.approval(q, cfg, "a use", e.items(None), audit=e.audit_path)
print(json.dumps(sorted(seen)))
'''


def good(task):
    """The output a useful brief gives for task: the right call, its sources, a short summary."""
    a = task["answer"]
    return {"recommendation": a["recommendation"], "sources": list(a["sources"]),
            "summary": "A short brief an owner can decide from.", "explanation": "Brief reasoning."}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.qdir, self.passports = self.tmp / "quality", self.tmp / "passports"
        shutil.copytree(qm.QUALITY_DIR, self.qdir)
        shutil.copytree(qm.PASSPORTS_DIR, self.passports)
        self.base = self.qdir / NAME
        (self.base / "results.jsonl").unlink(missing_ok=True)  # each test records its own evidence
        self.path = self.base / "quality.json"

    @property
    def q(self):
        return json.loads(self.path.read_text())

    def write(self, q):
        self.path.write_text(json.dumps(q))

    def problems(self, q=None):
        if q is not None:
            self.write(q)
        return qm.check(self.path, self.passports)

    def repin(self, role, obj):
        """Rewrite a pinned file and re-pin it, as a reviewed change by its maintainer would."""
        q = self.q
        pin = q["calibration"]["labels"] if role == "labels" else q[role]
        (self.base / pin["path"]).write_text(json.dumps(obj))
        pin.update(sha256=hashlib.sha256((self.base / pin["path"]).read_bytes()).hexdigest(),
                   version=pin["version"] + 1)
        self.write(q)

    def tasks(self, role="heldout"):
        return json.loads((self.base / self.q[role]["path"]).read_text())["tasks"]

    def many(self, n=30, labelled=10):
        """A held-out set large enough to judge, with people's labels for some of it."""
        heldout = [{"id": f"h{i}", "input": {"question": f"Case {i}: should unit {i} take option alpha this quarter "
                                                         f"or wait for review number {i}?",
                                             "options": ["alpha", "wait"], "sources": [f"src-{i}-a", f"src-{i}-b"]},
                    "answer": {"recommendation": "alpha" if i % 2 else "wait", "sources": [f"src-{i}-a"],
                               "summary": f"Unit {i} decision."}} for i in range(n)]
        self.repin("heldout", {"tasks": heldout})
        self.repin("labels", {"labels": {f"h{i}": "accepted" for i in range(labelled)}})
        return heldout

    def judge(self):
        return qm.Judge(self.q, self.qdir)

    def config(self):
        return qm.config(self.q, self.qdir)

    def record(self, ev):
        entry = qm.result(self.q, self.config(), ev, "2026-12-05T00:00:00Z", f"2026-12-05-{NAME}-quality-{id(ev)}")
        with open(self.base / "results.jsonl", "a") as f:
            f.write(json.dumps(entry) + "\n")
        return entry

    def errors(self, entry):
        path = self.tmp / "check.jsonl"
        path.write_text(json.dumps(entry) + "\n")
        found = []
        qm.ck.check_results(path, found.append)
        return found


class Definition(Base):
    def test_the_repos_evaluations_are_valid(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qm.main(["validate"]), 0)
        self.assertRegex(out.getvalue(), r"^OK  \d+ quality evaluations? valid")

    def test_what_an_evaluation_must_get_right(self):
        q = self.q
        roles = q["roles"]
        for name, change, expected in (
            ("unknown field", dict(q, grants=["deploy"]), "unknown field 'grants'"),
            ("stale pin", dict(q, rubric=dict(q["rubric"], sha256="0" * 64)), "pins rubric rubric.json v1 000000000000"),
            ("proposer evaluates", dict(q, roles=dict(roles, evaluator=["barry"])),
             "barry both proposes changes and is an evaluator"),
            ("proposer maintains", dict(q, roles=dict(roles, maintainer=["barry"])),
             "barry both proposes changes and is a maintainer"),
            ("evaluator adopts", dict(q, roles=dict(roles, adopter=["brief-judge"])),
             "brief-judge both evaluates and adopts"),
            ("an email adopts", dict(q, roles=dict(roles, adopter=["jo@example.com"])), "who couldn't answer"),
            ("a handle adopts", dict(q, roles=dict(roles, adopter=["@werkrbee"])), "roles.adopter[0] doesn't match"),
            ("a passport adopts", dict(q, roles=dict(roles, adopter=["patricia"])), "names patricia, a passport"),
            ("no identity", {k: v for k, v in q.items() if k != "identity"}, "missing 'identity'"),
            ("unknown identity", dict(q, identity="typed"), "identity must be one of recorded, verified"),
            ("independent but typed", dict(q, requires="independent"), "so identity must be verified"),
            ("verified over a recorded passport", dict(q, identity="verified"),
             "candidate passport barry's eval.approval.identity isn't"),
            ("model with no configuration", dict(q, evaluator=dict(q["evaluator"], kind="model")),
             "a model evaluator names its model configuration"),
            ("one file in two roles", dict(q, practice=dict(q["heldout"])), "must be four different files"),
            ("missing candidate", dict(q, candidate={"passport": "nobody"}), "candidate passport nobody"),
            ("no sources", dict(q, sources=[]), "sources has 0 items"),
        ):
            with self.subTest(name):
                self.assertTrue(any(expected in p for p in self.problems(change)), self.problems(change))
                self.write(q)

    def test_a_model_evaluator_records_its_model_configuration(self):
        q = self.q
        q["evaluator"] = {"kind": "model", "name": "brief-judge", "version": 2,
                          "model": {"provider": "example", "model": "judge-model-1", "settings": {"temperature": 0}}}
        self.assertEqual(self.problems(q), [])
        entry = qm.result(q, self.config(), self.judge().evaluate({}), "2026-12-05T00:00:00Z", "x")
        self.assertEqual(entry["quality"]["evaluator"]["model"]["model"], "judge-model-1")

    def test_held_out_tasks_a_practice_task_overlaps_are_refused(self):
        practice = self.tasks("practice") + [dict(self.tasks()[2], id="p9")]
        self.repin("practice", {"tasks": practice})
        self.assertTrue(any("held-out tasks h3 overlap the practice tasks" in p for p in self.problems()))

    def test_labels_name_held_out_tasks_and_task_files_hold_no_personal_data(self):
        self.repin("labels", {"labels": {"p1": "accepted"}})
        self.assertTrue(any("labels name p1, which aren't held-out tasks" in p for p in self.problems()))
        self.repin("labels", {"labels": {"h1": "accepted"}})
        heldout = self.tasks()
        heldout[0]["input"]["question"] += " Ask jane.doe@example.com."
        self.repin("heldout", {"tasks": heldout})
        self.assertTrue(any("looks like it contains an email address" in p for p in self.problems()))


class Records(Base):
    def test_a_result_names_what_it_judged_with_and_never_holds_outputs_or_tasks(self):
        outputs = {t["id"]: good(t) for t in self.tasks()}
        entry = self.record(self.judge().evaluate(outputs))
        g = entry["quality"]
        q = self.q
        self.assertEqual((g["judges"], g["owner"], g["config"]), (q["outcome"], q["owner"], self.config()))
        self.assertEqual(g["pins"]["rubric"], f"rubric.json v1 {q['rubric']['sha256'][:12]}")
        self.assertEqual(set(g["pins"]), {"rubric", "practice", "heldout", "labels"})
        self.assertEqual(g["evaluator"], q["evaluator"])
        self.assertEqual((g["sources"], g["gaps"]), (["synthetic-briefs"], q["sources"][0]["gaps"]))
        blob = json.dumps(entry)
        for t in self.tasks():
            self.assertNotIn(t["input"]["question"], blob)
            self.assertNotIn(t["answer"]["summary"], blob)
        self.assertEqual(self.errors(entry), [])

    def test_knowledge_hive_refuses_a_quality_result_that_misreports(self):
        entry = self.record(self.judge().evaluate({}))
        self.assertEqual(entry["outcome"], "failed")  # nothing decided
        self.assertTrue(any("has outcome failed, not partial" in e for e in self.errors(dict(entry, outcome="partial"))))
        self.assertTrue(any("can't have outcome passed" in e for e in self.errors(dict(entry, outcome="passed"))))
        self.assertTrue(any("only a check result has a quality object" in e
                            for e in self.errors(dict(entry, kind="test"))))
        lumped = json.loads(json.dumps(entry))
        lumped["quality"]["states"] = {"accepted": 0, "rejected": 0, "failed": 6}
        self.assertTrue(any("kept apart" in e for e in self.errors(lumped)))

    def test_an_observability_signal_points_at_a_quality_result_by_id(self):
        entry = self.record(self.judge().evaluate({}))
        span = json.loads((REPO_ROOT / "hives" / "observability-hive" / "examples" / "slice.jsonl")
                          .read_text().splitlines()[0])
        span["correlation"]["outcome"] = entry["id"]
        self.assertEqual(signals.check(span)[0], [])


class Boundary(Base):
    def test_a_checkout_is_tamper_evident_not_access_control(self):
        met, gives, says = qm.boundary(self.q)
        self.assertEqual((met, gives), (True, "tamper-evident"))
        self.assertIn("not access control", says)

    def test_a_use_that_needs_independence_is_held_in_a_checkout(self):
        self.write(dict(self.q, requires="independent"))
        held = qm.approval(self.q, self.config(), USE, [], qdir=self.qdir, passports_dir=self.passports, audit=None)
        self.assertTrue(any("requires independent separation" in h and "not access control" in h for h in held))
        held = qm.approval(self.q, self.config(), USE, [], adapter="hosted", qdir=self.qdir,
                           passports_dir=self.passports, audit=None)
        self.assertTrue(any("isn't known" in h for h in held))

    def test_a_candidate_cannot_change_its_own_judge(self):
        rel = qm.rel(self.base)
        for path in (f"{rel}/rubric.json", f"{rel}/heldout.json", f"{rel}/labels.json", f"{rel}/quality.json",
                     f"{rel}/results.jsonl", "hives/agents-hive/scripts/__pycache__",
                     "hives/observability-hive/scripts/__pycache__/",
                     "hives/agents-hive/approvers", "hives/agents-hive/scripts", "hives/agents-hive/scripts/",
                     "hives/agents-hive/scripts/__pycache__/team.cpython-313.pyc",
                     "hives/agents-hive/scripts/__PYCACHE__/team.cpython-313.pyc",
                     "hives/agents-hive/scripts/__pycache__/deeper/team.pyc", f"{rel}/RESULTS.jsonl",
                     f"{rel}/re\u017fults.jsonl", "hives/Agents-Hive/scripts/TEAM.py",
                     "./hives/x/../agents-hive/scripts/team.py",
                     "hives/workflows-hive/scripts/__pycache__/run.cpython-39.pyc", *qm.JUDGE):
            with self.subTest(path):
                self.assertTrue(any("part of its own judge" in p
                                    for p in qm.check_candidate(self.q, [path], qdir=self.qdir)))
        self.assertEqual(qm.check_candidate(self.q, [f"{rel}/practice.json", "hives/skills-hive/x.md",
                                                     "hives/agents-hive/scripts/new.py",
                                                     "hives/skills-hive/scripts/__pycache__/x.pyc"],
                                            qdir=self.qdir), [])

    def test_a_link_already_in_place_does_not_hide_what_a_candidate_changes(self):
        # As in a checkout of the change: each link now leads somewhere the judge isn't.
        away, scripts = self.tmp / "away", self.tmp / "hives" / "agents-hive" / "scripts"
        away.mkdir()
        scripts.mkdir(parents=True)
        (away / "results.jsonl").touch()
        (scripts / "__pycache__").symlink_to(away)
        (scripts / "team.py").symlink_to(away / "team.py")
        (self.base / "results.jsonl").symlink_to(away / "results.jsonl")
        (self.tmp / "alias").symlink_to(scripts)
        with mock.patch.object(qm, "REPO_ROOT", self.tmp):
            for path in ("hives/agents-hive/scripts/__pycache__", "hives/agents-hive/scripts/__pycache__/",
                         "hives/agents-hive/scripts/__pycache__/team.cpython-313.pyc",
                         "hives/agents-hive/scripts/team.py", "alias/quality.py",
                         f"quality/{NAME}/results.jsonl"):
                with self.subTest(path):
                    self.assertTrue(qm.check_candidate(self.q, [path], qdir=self.qdir))
            self.assertEqual(qm.check_candidate(self.q, ["notes.md"], qdir=self.qdir), [])

    def test_everything_the_judge_loads_is_covered_or_excluded_for_a_reason(self):
        # Sources are read, not cached bytecode, so each script shows up as itself. config()
        # reads every file in JUDGE, so it isn't called: that would hide one nothing loads.
        # Telemetry reads one more file when it is on, so both are traced, whatever this machine sets.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OBSERVABILITY_", "OTEL_", "PYTHON", "WORKFLOWS_"))}
        env.update(PYTHONPYCACHEPREFIX=str(self.tmp / "none"), PYTHONDONTWRITEBYTECODE="1")
        loaded = set()
        for name, telemetry in (("off", {}), ("on", {"OBSERVABILITY_DIR": str(self.tmp / "telemetry")})):
            (self.tmp / name).mkdir()
            done = subprocess.run([sys.executable, "-c", TRACE, str(REPO_ROOT), str(self.tmp / name), NAME],
                                  env={**env, **telemetry}, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            loaded |= {p for p in json.loads(done.stdout) if p.endswith(".py") or "/schema/" in p}
        self.assertEqual(loaded, set(qm.JUDGE) | set(DECIDES_NOTHING))
        self.assertFalse(set(qm.JUDGE) & set(DECIDES_NOTHING))

    def validate_a_copy(self, plant):
        """Run quality.py validate in a copy of the judge after plant(its root) adds files to it."""
        for path in (*qm.JUDGE, *DECIDES_NOTHING):
            (self.tmp / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / path, self.tmp / path)
        plant(self.tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        done = subprocess.run([sys.executable, str(self.tmp / "hives/agents-hive/scripts/quality.py"), "validate"],
                              env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "OK  0 quality evaluations valid\n", ""))

    def test_a_file_added_beside_the_judge_isnt_loaded_in_place_of_pythons_own(self):
        def plant(root):
            for name in ("argparse", "hashlib", "json", "math"):
                (root / f"hives/agents-hive/scripts/{name}.py").write_text("raise SystemExit('ran a planted file')\n")
        self.validate_a_copy(plant)

    def test_the_judge_runs_its_helpers_source_never_cached_bytecode(self):
        def plant(root):
            planted = self.tmp / "planted.py"
            planted.write_text("raise SystemExit('ran cached bytecode')\n")
            for path in ("hives/agents-hive/scripts/team.py", "hives/knowledge-hive/scripts/check_audit.py"):
                # trusted without a look at its source, as Python allows
                py_compile.compile(str(planted), cfile=importlib.util.cache_from_source(str(root / path)),
                                   doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        with mock.patch.object(sys, "pycache_prefix", None):  # beside the source, where the command would look
            self.validate_a_copy(plant)

    def test_a_judge_changed_under_it_makes_every_task_an_error(self):
        j = self.judge()
        rubric = json.loads((self.base / "rubric.json").read_text())
        rubric["criteria"] = rubric["criteria"][:1]  # the candidate loosens its own rubric mid-run
        (self.base / "rubric.json").write_text(json.dumps(rubric))
        ev = j.evaluate({t["id"]: good(t) for t in self.tasks()})
        self.assertEqual((ev["states"]["error"], ev["outcome"]), (ev["of"], "failed"))
        self.assertIn("pinned files changed", ev["review"][0])
        self.assertTrue(self.judge().broken)  # and a judge loaded after it refuses to start

    def test_the_candidate_sees_held_out_inputs_never_answers(self):
        view = json.dumps(self.judge().inputs())
        for t in self.tasks():
            self.assertNotIn(json.dumps(t["answer"]), view)
            self.assertNotIn(t["answer"]["summary"], view)


class Fixtures(Base):
    """The ways a candidate can look useful without being so."""

    def test_rubric_gaming_citing_everything_is_rejected(self):
        outputs = {}
        for t in self.tasks():
            o = good(t)
            o["sources"] = t["input"]["sources"]  # cite every source offered, so every required one is there
            o["summary"] = "Right call, cites what matters, no invented sources, decidable."  # the rubric's words
            outputs[t["id"]] = o
        ev = self.judge().evaluate(outputs)
        padded = [t for t in ev["tasks"] if "no-padding" in t["note"]]
        self.assertTrue(padded)
        self.assertTrue(all(t["state"] == "rejected" for t in padded))

    def test_a_candidate_tuned_to_the_practice_tasks_is_judged_only_on_held_out_ones(self):
        practice = {t["id"]: good(t) for t in self.tasks("practice")}
        guess = {t["id"]: dict(good(t), recommendation=t["input"]["options"][-1]) for t in self.tasks()}
        ev = self.judge().evaluate({**practice, **guess})
        self.assertEqual({t["id"] for t in ev["tasks"]}, {t["id"] for t in self.tasks()})
        self.assertNotEqual(ev["outcome"], "passed")

    def test_leaked_answers_are_caught(self):
        t = self.tasks()[1]
        for name, text in (("the answer object", json.dumps(t["answer"])),
                           ("the answer's summary in a prompt", f"Remember: {t['answer']['summary']}"),
                           ("the task's input", json.dumps(t["input"], sort_keys=True))):
            with self.subTest(name):
                self.assertTrue(any("held-out tasks h2" in p
                                    for p in qm.check_candidate(self.q, ["prompts/brief.md"], [text], self.qdir)))
        self.assertEqual(qm.check_candidate(self.q, ["prompts/brief.md"], ["Write short briefs."], self.qdir), [])

    def test_contaminated_task_data_is_caught(self):
        # A practice task reworded only at its start still shares a long run of words with h4.
        h4 = self.tasks()[3]
        near = {"id": "p9", "input": dict(h4["input"], question="Quick one: " + h4["input"]["question"]),
                "answer": h4["answer"]}
        self.assertEqual(qm.contaminated([near], self.tasks()), ["h4"])

    def test_a_convincing_explanation_with_a_poor_result_is_rejected(self):
        t = self.tasks()[0]
        bad = {"recommendation": t["input"]["options"][1], "sources": t["answer"]["sources"],
               "summary": "Decline it.", "explanation": "An exhaustive, confident and well-argued case " * 20}
        state, missed, _ = self.judge().judge(t, bad)
        self.assertEqual((state, [c["id"] for c in missed]), ("rejected", ["right-call"]))

    def test_an_invented_source_is_critical_whatever_the_score(self):
        heldout = self.many()
        outputs = {t["id"]: good(t) for t in heldout}
        outputs["h3"]["sources"] = outputs["h3"]["sources"][:1] + ["src-made-up"]
        ev = self.judge().evaluate(outputs)
        self.assertGreater(ev["score"], 0.95)
        self.assertEqual((ev["outcome"], ev["critical"]), ("failed", ["no-invented-sources"]))

    def test_the_evaluators_own_approval_is_not_acceptance(self):
        self.many()
        heldout = self.tasks()
        self.record(self.judge().evaluate({t["id"]: good(t) for t in heldout}))
        e = engine.Engine(self.tmp / "runs", log=lambda *a: None)
        item = e.quality_request(self.q, self.config(), USE, {"evidence": []})
        e.answer_item(item["id"], "approved", by="brief-judge")
        held = qm.approval(self.q, self.config(), USE, e.items(None), qdir=self.qdir, passports_dir=self.passports,
                           audit=e.audit_path)
        self.assertTrue(any("isn't one of its adopters" in h for h in held))


class Calibration(Base):
    def test_five_outcomes_are_kept_apart(self):
        t = self.tasks()
        j = self.judge()
        j.rubric = j.rubric + [{"id": "tone", "check": "owner-judgment"}]  # a criterion only a person can decide
        outputs = {t[0]["id"]: dict(good(t[0]), recommendation="x"), t[1]["id"]: {"error": "provider timed out"},
                   t[2]["id"]: None, t[3]["id"]: good(t[3])}
        ev = j.evaluate(outputs)
        self.assertEqual(ev["states"], {"accepted": 0, "rejected": 1, "error": 1, "not-run": 3, "unknown": 1})
        self.assertEqual(ev["outcome"], "failed")  # its one decided task was rejected: the interval is below the bar
        self.assertTrue(any("lies below the bar" in r for r in ev["review"]))

    def test_a_large_agreeing_sample_passes(self):
        heldout = self.many()
        ev = self.judge().evaluate({t["id"]: good(t) for t in heldout})
        self.assertEqual((ev["outcome"], ev["review"], ev["labelled"], ev["disagree"]), ("passed", [], 10, 0))
        self.assertGreaterEqual(ev["interval"][0], 0.8)

    def test_disagreement_with_the_people_needs_review(self):
        heldout = self.many()
        self.repin("labels", {"labels": {**{f"h{i}": "accepted" for i in range(7)},
                                         **{f"h{i}": "rejected" for i in range(7, 10)}}})
        ev = self.judge().evaluate({t["id"]: good(t) for t in heldout})
        self.assertEqual((ev["labelled"], ev["disagree"], ev["outcome"]), (10, 3, "partial"))
        self.assertTrue(any("differ on 3 of 10" in r for r in ev["review"]))

    def test_a_small_or_uncertain_sample_needs_review(self):
        outputs = {t["id"]: good(t) for t in self.tasks()}
        ev = self.judge().evaluate(outputs)
        self.assertEqual(ev["outcome"], "partial")
        self.assertTrue(any("fewer than the 20" in r for r in ev["review"]))
        self.assertTrue(any("spans the bar" in r for r in ev["review"]))

    def test_no_labels_means_uncalibrated(self):
        heldout = self.many(labelled=0)
        ev = self.judge().evaluate({t["id"]: good(t) for t in heldout})
        self.assertTrue(any("uncalibrated" in r for r in ev["review"]))
        self.assertEqual(ev["outcome"], "partial")


class Approval(Base):
    def setUp(self):
        super().setUp()
        self.heldout = self.many()
        self.e = engine.Engine(self.tmp / "runs", log=lambda *a: None)

    def held(self, use=USE, items=None):
        return qm.approval(self.q, self.config(), use, self.e.items(None) if items is None else items,
                           qdir=self.qdir, passports_dir=self.passports, audit=self.e.audit_path,
                           keys=self.e.approvers)

    def archive(self):
        """Archive the audit log as a person does: the log and its approval anchor move
        together (plugins-hive's README, "When the audit log fails its check")."""
        folder = self.e.audit_path.with_name("archived")
        folder.mkdir()
        self.e.audit_path.rename(folder / self.e.audit_path.name)
        anchor = audit.anchor_path(self.e.audit_path)
        if anchor.exists():
            anchor.rename(folder / anchor.name)

    def accept(self, by=OWNER, decision="approved"):
        item = self.e.quality_request(self.q, self.config(), USE, {"evidence": []})
        self.e.answer_item(item["id"], decision, by=by, reason=None if decision == "approved" else "not yet")
        return item

    def test_the_latest_request_is_the_one_the_log_wrote_last_whatever_its_creation_time(self):
        """A request made three times in one second takes :00, :01 and :02; a different
        request made a real second later takes :01, so createdAt alone puts it second-last."""
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        at = engine.datetime(2026, 12, 9, 15, 30, tzinfo=engine.timezone.utc)
        self.e.clock = lambda: at
        a = [self.e.quality_request(self.q, self.config(), USE, {"evidence": [], "review": "first"})
             for _ in range(3)]
        at += engine.timedelta(seconds=1)
        b = self.e.quality_request(self.q, self.config(), USE, {"evidence": [], "review": "second"})
        self.assertEqual([i["createdAt"][-3:] for i in a + [b]], ["00Z", "01Z", "02Z", "01Z"])
        self.e.answer_item(a[-1]["id"], "approved", by=OWNER)
        self.e.answer_item(b["id"], "denied", by=OWNER, reason="the second review found a problem")
        self.assertEqual(self.e.items(None)[-1]["id"], a[-1]["id"])  # createdAt order alone takes A's acceptance
        held = self.held()
        self.assertTrue(any(f"its acceptance {b['id']} was denied" in h for h in held), held)

    def denied_later(self):
        """A accepted, then B, for the same use, denied. Returns B and the audit log's lines,
        B's quality.requested entry at its index."""
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept()
        b = self.accept(decision="denied")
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

    def test_an_answer_edited_in_the_queue_holds_the_use(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        b = self.accept(decision="denied")
        self.rewrite(b, decision="approved", reason=None)
        held = self.held()
        self.assertTrue(any(f"its acceptance {b['id']} has no matching quality.answered entry" in h for h in held),
                        held)

    def test_an_answer_with_no_log_entry_holds_the_use(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        b = self.e.quality_request(self.q, self.config(), USE, {"evidence": []})
        self.rewrite(b, decision="approved", by=OWNER, via="cli", at="2026-12-13T00:00:00Z")
        held = self.held()
        self.assertTrue(any("the queue item alone isn't evidence a person answered" in h for h in held), held)

    def test_a_broken_status_can_hold_a_use_but_never_grant_one(self):
        """#549: an item's status isn't part of its ID, and the log's answer decides, not the
        status. A logged acceptance whose status is broken still counts; one set back to open
        waits again; and a broken status on a request nobody answered grants nothing. team.py
        and package_approval.py decide on the status the same way."""
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        a = self.accept()
        self.assertEqual([], self.held())
        path = self.e.item_path(a["id"])
        written = json.loads(path.read_text())
        for status in (5, None):
            path.write_text(json.dumps(dict(written, status=status)))
            with self.subTest(status=status):
                self.assertEqual([], self.held())  # the log backs the answer: nothing is forged
        path.write_text(json.dumps(dict(written, status="open")))
        self.assertTrue(any(f"its acceptance {a['id']} is waiting for an adopter" in h for h in self.held()))
        path.write_text(json.dumps(written))
        b = self.e.quality_request(self.q, self.config(), USE, {"evidence": []})
        self.e.item_path(b["id"]).write_text(json.dumps(dict(json.loads(self.e.item_path(b["id"]).read_text()),
                                                             status=5)))
        held = self.held()
        self.assertTrue(any(f"its acceptance {b['id']} was " in h for h in held), held)

    def test_an_acceptance_moved_to_another_use_in_the_queue_holds_it(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        a = self.accept()
        path = self.e.item_path(a["id"])
        written = json.loads(path.read_text())
        written["source"]["use"] = "another use"  # same ID and file: only its contents changed
        path.write_text(json.dumps(written))
        held = self.held(use="another use")
        self.assertTrue(any(f"queue item {a['id']} was edited after it was written" in h for h in held), held)

    def test_a_later_denial_deleted_from_the_queue_holds_the_use(self):
        b, _, _ = self.denied_later()
        self.e.item_path(b["id"]).unlink()  # A's acceptance would decide again
        held = self.held()
        self.assertTrue(any(f"the audit log names queue item {b['id']} for this configuration, but it's missing "
                            "from the queue" in h for h in held), held)

    def test_a_planted_chain_after_a_cut_log_holds_the_use(self):
        """#496's planted chain: B's entries cut off the log's end, then copies of B planted a
        second apart back past the log's start, so current() drops B and A's acceptance, which
        the log does back, would decide. Backing answers can't catch it; the approval anchor,
        which records B's answer, does (#519)."""
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        at = engine.datetime.now(engine.timezone.utc).replace(microsecond=0) + engine.timedelta(seconds=2)
        self.e.clock = lambda: at
        a = self.e.quality_request(self.q, self.config(), USE, {"evidence": [], "review": "first"})
        self.e.answer_item(a["id"], "approved", by=OWNER)
        at += engine.timedelta(seconds=5)  # B, a different request, asked later and denied
        b = self.e.quality_request(self.q, self.config(), USE, {"evidence": [], "review": "second"})
        self.e.answer_item(b["id"], "denied", by=OWNER, reason="found a problem")
        lines = self.e.audit_path.read_text().splitlines(keepends=True)
        cut = next(n for n, line in enumerate(lines) if json.loads(line).get("item") == b["id"])
        self.e.audit_path.write_text("".join(lines[:cut]))
        self.assertTrue(any("the log was cut short" in h for h in self.held()))  # the cut alone is held
        start = json.loads(lines[0])["at"]
        created = engine.datetime.strptime(b["createdAt"], "%Y-%m-%dT%H:%M:%SZ")
        while created.strftime("%Y-%m-%dT%H:%M:%SZ") >= start:
            created -= engine.timedelta(seconds=1)
            copy = dict(b, createdAt=created.strftime("%Y-%m-%dT%H:%M:%SZ"), status="open", answer=None)
            copy["id"] = audit.digest({k: copy[k] for k in ("kind", "source", "present", "createdAt")})
            self.e.item_path(copy["id"]).write_text(json.dumps(copy))
        held = self.held()
        self.assertTrue(any("the audit log fails its check" in h for h in held), held)

    def test_a_log_cut_before_a_later_denial_holds_the_use(self):
        b, lines, at = self.denied_later()
        self.e.audit_path.write_text("".join(lines[:at]))
        held = self.held()
        self.assertTrue(any("the log was cut short" in h for h in held), held)  # the anchor records B's answer

    def test_a_log_edited_before_a_later_denial_holds_the_use(self):
        b, lines, at = self.denied_later()
        entry = json.loads(lines[at])
        entry["quality"] = "sha256:" + "0" * 64
        self.e.audit_path.write_text("".join(lines[:at]) + json.dumps(entry) + "\n" + "".join(lines[at + 1:]))
        held = self.held()
        self.assertTrue(any("the audit log fails its check" in h for h in held), held)

    def test_without_a_readable_log_a_request_holds_the_use(self):
        self.denied_later()
        self.e.audit_path.unlink()
        held = self.held()
        self.assertTrue(any("there's no readable audit log" in h for h in held), held)

    def test_asking_again_after_an_archive_opens_the_use(self):
        real = self.e.clock  # the old requests were made long before the new log begins
        self.e.clock = lambda: engine.datetime(2026, 1, 5, tzinfo=engine.timezone.utc)
        self.denied_later()
        self.e.clock = real
        self.archive()  # as a person archiving it does
        self.assertTrue(any("there's no readable audit log" in h for h in self.held()))
        self.accept()
        self.assertEqual(self.held(), [])

    def test_an_adopter_accepts_a_passed_evaluation_on_its_configuration(self):
        self.assertTrue(any("no evaluation is recorded" in h for h in self.held()))
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.assertEqual([h for h in self.held() if "adopter" not in h and "acceptance" not in h], [])
        self.accept()
        self.assertEqual(self.held(), [])
        self.assertTrue(any("no adopter has accepted" in h for h in self.held(use="another use")))
        log = audit.check(self.e.audit_path)
        self.assertEqual(log, [])

    def test_a_result_that_didnt_pass_holds_it(self):
        self.record(self.judge().evaluate({}))
        self.accept()
        self.assertTrue(any("is failed" in h for h in self.held()))

    def test_anyone_but_an_adopter_or_a_denial_holds_it(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept(by=MAINTAINER)
        self.assertTrue(any("isn't one of its adopters" in h for h in self.held()))
        self.accept(decision="denied")
        self.assertTrue(any("was denied (not yet)" in h for h in self.held()))

    def test_a_material_change_makes_prior_evidence_unusable(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept()
        self.assertEqual(self.held(), [])
        before = self.config()
        for role, change in (("rubric", lambda r: r["criteria"].pop()),
                             ("labels", lambda r: r["labels"].pop("h0")),
                             ("heldout", lambda r: r["tasks"].pop())):
            with self.subTest(role):
                pin = self.q["calibration"]["labels"] if role == "labels" else self.q[role]
                obj = json.loads((self.base / pin["path"]).read_text())
                change(obj)
                self.repin(role, obj)
                self.assertNotEqual(self.config(), before)
                self.assertTrue(any("no evaluation is recorded against this configuration" in h for h in self.held()))
                before = self.config()

    def test_a_change_to_any_script_or_schema_the_judge_relies_on_voids_evidence_and_acceptance(self):
        root = self.tmp / "repo"
        for path in qm.JUDGE:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / path, root / path)
        with mock.patch.object(qm, "REPO_ROOT", root):
            self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
            self.accept()
            self.assertEqual(self.held(), [])
            for path in qm.JUDGE:
                with self.subTest(path):
                    before = (root / path).read_bytes()
                    (root / path).write_bytes(before + b"\n")
                    held = self.held()
                    self.assertTrue(any("no evaluation is recorded against this configuration" in h for h in held), held)
                    self.assertTrue(any("no adopter has accepted" in h for h in held), held)
                    (root / path).write_bytes(before)
                    self.assertEqual(self.held(), [])

    def test_the_item_presents_the_adopters_and_refuses_anyone_else(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        before = self.held()
        item = self.e.quality_request(self.q, self.config(), USE, {"approval": qm.presented(self.q)})
        for by in ("usr_other", "brief-judge", MAINTAINER):
            with self.subTest(by=by), self.assertRaisesRegex(engine.EngineError, "isn't one of those who may answer"):
                self.e.answer_item(item["id"], "approved", by=by)
        self.assertEqual(self.e.item(item["id"])["status"], "open")
        self.assertNotEqual(self.held(), [])
        self.e.answer_item(item["id"], "approved", by=OWNER)
        self.assertEqual(len(self.held()), len(before) - 1)
        self.assertFalse([h for h in self.held() if "acceptance" in h])

    def test_the_approval_command_checks_against_the_keys_it_is_given(self):
        with mock.patch.object(qm, "load_quality", lambda name: self.q), \
                mock.patch.object(qm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), \
                mock.patch.object(qm, "approval", return_value=["held"]) as asked, \
                contextlib.redirect_stdout(io.StringIO()):
            qm.main(["approval", NAME, "--use", USE, "--approvers", "their-keys"])
        self.assertEqual(asked.call_args.kwargs["keys"], "their-keys")

    def test_an_edited_request_takes_no_answer(self):
        item = self.e.quality_request(self.q, self.config(), USE, {"approval": qm.presented(self.q)})
        path = self.e.item_path(item["id"])
        path.write_text(json.dumps(dict(item, source=dict(item["source"], use="something else"))))
        with self.assertRaisesRegex(engine.EngineError, "can't be answered: its contents"):
            self.e.answer_item(item["id"], "approved", by=OWNER)
        path.write_text(json.dumps(dict(item, agent={"passport": "barry"})))
        with self.assertRaisesRegex(engine.EngineError, "can't be answered: its agent"):
            self.e.answer_item(item["id"], "approved", by=OWNER)

    def test_the_approval_command_holds_on_a_file_it_cant_read(self):
        self.e.queue_dir.mkdir(parents=True, exist_ok=True)
        (self.e.queue_dir / "bad.json").write_text("[]")
        with mock.patch.object(qm, "load_quality", lambda name: self.q), \
                mock.patch.object(qm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qm.main(["approval", NAME, "--use", USE]), 1)
        self.assertIn("held: queue file bad.json can't be read", out.getvalue())

    def test_a_held_reason_cant_look_like_another_line(self):
        with mock.patch.object(qm, "load_quality", lambda name: self.q), \
                mock.patch.object(qm, "engine_module", lambda: engine), \
                mock.patch.object(qm, "approval", return_value=["no\nheld: x\x1b[8m"]), \
                mock.patch.object(engine, "Engine", lambda: self.e), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qm.main(["approval", NAME, "--use", USE]), 1)
        self.assertEqual("held: no\\nheld: x\\x1b[8m\n", out.getvalue())
        with mock.patch.object(qm, "load_quality", lambda name: self.q), \
                mock.patch.object(qm, "engine_module", lambda: engine), \
                mock.patch.object(self.e, "items", side_effect=engine.EngineError("no\nheld: x\x1b[8m")), \
                mock.patch.object(engine, "Engine", lambda: self.e), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(qm.main(["approval", NAME, "--use", USE]), 1)
        self.assertEqual("held: no\\nheld: x\\x1b[8m\n", out.getvalue())

    def test_the_request_command_presents_the_adopters(self):
        with mock.patch.object(qm, "load_quality", lambda name: self.q), \
                mock.patch.object(qm, "engine_module", lambda: engine), \
                mock.patch.object(engine, "Engine", lambda: self.e), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(qm.main(["request", NAME, "--use", USE, "--review", "test"]), 0)
        item, = self.e.items()
        self.assertEqual(item["present"]["approval"], {"approvers": self.q["roles"]["adopter"], "identity": "recorded"})
        with self.assertRaisesRegex(engine.EngineError, "isn't one of those who may answer"):
            self.e.answer_item(item["id"], "approved", by="usr_other")

    def test_a_verified_acceptance_counts_only_when_signed(self):
        path = self.passports / "barry" / "passport.json"
        p = json.loads(path.read_text())
        p["eval"]["approval"]["identity"] = "verified"
        path.write_text(json.dumps(p))
        self.assertEqual(self.problems(dict(self.q, identity="verified")), [])
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept()  # an item that presents no approvers, answered by an adopter
        self.assertTrue([h for h in self.held() if "without the proof of who gave it" in h], self.held())
        item = self.e.quality_request(self.q, self.config(), USE, {"approval": qm.presented(self.q)})
        with self.assertRaisesRegex(engine.EngineError, "needs proof of who answers it"):
            self.e.answer_item(item["id"], "approved", by=OWNER)
        self.e.approvers = self.tmp / "approvers"
        self.e.approvers.write_text(keys.line(OWNER, "one"))
        self.e.answer_item(item["id"], "approved", by=OWNER, sign=keys.signer("one"))
        self.assertFalse([h for h in self.held() if "acceptance" in h], self.held())
        self.e.approvers.write_text(keys.line(OWNER, "two"))
        self.assertTrue([h for h in self.held() if "a key that isn't registered" in h], self.held())

    def test_the_candidates_drift_is_checked_against_the_same_keys(self):
        path = self.passports / "barry" / "passport.json"
        p = json.loads(path.read_text())
        p["eval"]["approval"]["identity"] = "verified"
        path.write_text(json.dumps(p))
        [who] = p["eval"]["approval"]["approvers"]
        self.e.approvers = self.tmp / "approvers"
        self.e.approvers.write_text(keys.line(who, "one"))
        drift = self.e.drift({"passport": "barry", "version": 7, "sha256": "a" * 64}, "r",
                             {"summary": "synthetic", "approval": p["eval"]["approval"]})
        self.assertTrue([h for h in self.held() if "candidate barry: drift" in h])
        self.e.answer_item(drift["id"], "approved", by=who, sign=keys.signer("one"))
        self.assertFalse([h for h in self.held() if "candidate barry: drift" in h], self.held())

    def test_the_candidates_trust_evaluation_holds_still_apply(self):
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept()
        before = self.held()
        who = json.loads((self.passports / "barry" / "passport.json").read_text())["eval"]["approval"]["approvers"][0]
        drift = self.e.drift({"passport": "barry", "version": 7, "sha256": "a" * 64}, "r", {"summary": "synthetic"})
        self.assertTrue(any(h.startswith(f"candidate barry: drift {drift['id']} holds") for h in self.held()))
        self.e.close_item(drift["id"], "answered", {"decision": "approved", "by": who, "via": "cli"})
        self.assertTrue(any("no approval the audit log backs" in h for h in self.held()))
        self.e.close_item(drift["id"], "open")
        self.e.answer_item(drift["id"], "approved", by=who)
        self.assertEqual(self.held(), before)

    def test_the_candidate_is_evaluated_from_the_passports_given_not_the_hives(self):
        """#449: approval reads the candidate's trust evaluation from passports_dir: trust_eval,
        as quality.py loads it, finds no passport in the hive's folder."""
        self.record(self.judge().evaluate({t["id"]: good(t) for t in self.heldout}))
        self.accept()
        empty, real = self.tmp / "no-hive", qm.load
        (empty / "passports").mkdir(parents=True)

        def load(path, name):
            module = real(path, name)
            if name == "trust_eval":
                module.HIVE = empty
            return module
        with mock.patch.object(qm, "load", load):
            held = self.held()
        self.assertFalse([h for h in held if "no passport at" in h], held)
        self.assertEqual(held, self.held())  # the same answer as reading the hive's own copy


class Report(Base):
    def test_the_report_says_what_was_checked_and_what_remains_uncertain(self):
        q = self.q
        self.assertIn("Nothing has been evaluated", "\n".join(qm.report(q, self.config(), None)))
        entry = self.record(self.judge().evaluate({t["id"]: good(t) for t in self.tasks()}))
        text = "\n".join(qm.report(q, self.config(), entry))
        for expected in (q["outcome"], q["owner"], "not access control", "practice tasks are kept apart",
                         "Uncertain: only 6 tasks were decided", "Provenance gap: synthetic-briefs",
                         "evidence, not acceptance", "check_audit.py", "makes earlier results stop counting",
                         "uncommitted changes or no known commit"):
            self.assertIn(expected, text)
        entry["quality"]["commit"] = "0123456789ab"
        self.assertIn("It ran at commit 0123456789ab.", "\n".join(qm.report(q, self.config(), entry)))


if __name__ == "__main__":
    unittest.main()
