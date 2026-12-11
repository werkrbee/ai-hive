"""Owner cards, harness start profiles, simulated selection and handoffs, and references.

Every case is synthetic and offline: no model, harness or network is called.
"""
import contextlib
import copy
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HIVE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HIVE / "scripts"))
import skill_card as sc  # noqa: E402

SKILL = "discover-outcomes"


def card():
    return sc.load(sc.CARDS / f"{SKILL}.json")


def quiet(fn, *a):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = fn(*a)
    return code, out.getvalue()


class Repo(unittest.TestCase):
    def test_check_passes(self):
        code, out = quiet(sc.check)
        self.assertEqual(code, 0, out)
        self.assertIn("1 skill card and 2 adapter profiles valid", out)

    def test_card_facts_come_from_the_skill(self):
        md = sc.render(card(), sc.profiles())
        use, skip = sc.sentences(sc.frontmatter(sc.skill_path(SKILL))["description"])
        self.assertIn(use, md)
        self.assertIn(skip, md)
        self.assertIn(sc.section(sc.skill_path(SKILL), "Example"), md)
        for key in ("description", "name", "example", "use_when", "skip_when"):
            self.assertNotIn(key, card(), "the card mustn't copy what SKILL.md says")

    def test_profiles_name_registry_harnesses_with_skills(self):
        profs = sc.profiles()
        self.assertEqual(sorted(profs), ["codex", "grok-build"])
        self.assertEqual(sc.check_profile("codex", profs["codex"], sc.load(sc.REGISTRY)), [])

    def test_a_profile_for_a_harness_without_skills_is_refused(self):
        reg = sc.load(sc.REGISTRY)
        prof = dict(sc.profiles()["codex"], harness="nonesuch")
        self.assertTrue(sc.check_profile("codex", prof, reg))

    def test_rendered_card_is_current_and_says_simulated(self):
        md = (sc.CARDS / f"{SKILL}.md").read_text()
        self.assertEqual(md, sc.render(card(), sc.profiles()))
        self.assertIn("Native behavior isn't verified", md)
        self.assertIn("grants it no authority", md)


class Start(unittest.TestCase):
    def setUp(self):
        self.profs = sc.profiles()

    def test_both_needs_no_setting(self):
        for h in ("codex", "grok-build"):
            ok, setting, _ = sc.start_on(card(), self.profs[h])
            self.assertTrue(ok)
            self.assertIsNone(setting)

    def test_owner_only_maps_to_each_adapter_setting(self):
        c = dict(card(), start="owner")
        _, codex, _ = sc.start_on(c, self.profs["codex"])
        _, grok_build, _ = sc.start_on(c, self.profs["grok-build"])
        self.assertEqual(codex["setting"], "policy.allow_implicit_invocation: false")
        self.assertEqual(grok_build["setting"], "disable-model-invocation: true")
        self.assertIn("adapter setting", codex["where"])

    def test_agent_only_is_unsupported_and_says_so(self):
        c = dict(card(), start="agent")
        for h in ("codex", "grok-build"):
            ok, _, says = sc.start_on(c, self.profs[h])
            self.assertFalse(ok)
            self.assertIn("can't be stopped", says)

    def test_unprofiled_harness_is_unknown(self):
        code, out = quiet(sc.main, ["start", SKILL, "gemini-cli"])
        self.assertEqual(code, 1)
        self.assertIn("unknown", out)

    def test_owner_only_skill_is_never_selected_implicitly(self):
        skills = sc.known_skills()
        skills[SKILL] = (skills[SKILL][0], "owner")
        prompt = "ambiguous product requests, solution-first ideas, customer discovery"
        self.assertNotIn(SKILL, sc.simulate(prompt, self.profs["codex"], skills))
        self.assertEqual(sc.simulate("$" + SKILL + " please", self.profs["codex"], skills), [SKILL])


class Selection(unittest.TestCase):
    def test_cases_cover_positive_negative_and_overlap(self):
        kinds = {c["kind"] for c in sc.load(sc.CASES / SKILL / "selection.json")["cases"]}
        self.assertEqual(kinds, {"positive", "negative", "overlap"})

    def test_outcomes(self):
        self.assertEqual(sc.outcome(SKILL, [SKILL]), "matched")
        self.assertEqual(sc.outcome(SKILL, []), "missed")
        self.assertEqual(sc.outcome(SKILL, ["barry"]), "mistaken")
        self.assertEqual(sc.outcome(SKILL, ["barry", SKILL]), "ambiguous")
        self.assertEqual(sc.outcome("none", ["barry"]), "mistaken")
        self.assertEqual(sc.outcome("ambiguous", ["barry", SKILL]), "matched")

    def test_explicit_start_uses_each_harness_prefix(self):
        profs, skills = sc.profiles(), sc.known_skills()
        self.assertEqual(sc.simulate("/" + SKILL + " now", profs["grok-build"], skills), [SKILL])
        self.assertNotEqual(sc.simulate("/" + SKILL + " now", profs["codex"], skills), [SKILL])

    def test_recorded_selection_must_reproduce(self):
        c = card()
        for ev in c["evidence"]:
            if ev.get("cases") == "selection":
                ev["result"] = {"matched": 9}
        errs = sc.evidence_errors(c, sc.profiles())
        self.assertTrue(any("no longer gives" in e for e in errs), errs)

    def test_evidence_for_another_skill_version_is_stale(self):
        c = card()
        c["evidence"][0]["skill"] = "sha256:" + "0" * 64
        self.assertTrue(any("another version" in e for e in sc.evidence_errors(c, sc.profiles())))

    def test_native_evidence_needs_harness_version_and_how(self):
        c = card()
        c["evidence"].append({"date": "2026-12-05", "level": "native", "what": "a run",
                              "skill": sc.digest(sc.SKILLS / SKILL)})
        self.assertTrue(any("native evidence" in e for e in sc.evidence_errors(c, sc.profiles())))


class Handoffs(unittest.TestCase):
    def judge(self, **case):
        return sc.judge_handoff(card(), dict({"brief": None, "plan": []}, **case))

    def test_recorded_cases_match(self):
        self.assertTrue(all(r["outcome"] == "matched" for r in sc.handoff_cases(card())))

    def test_required_fields_exist_in_the_brief_reference(self):
        fields = sc.brief_fields(card())
        self.assertIn("Acceptance criteria", fields)
        self.assertEqual(len(fields), 10)

    def test_a_required_field_the_brief_lacks_is_refused(self):
        c = copy.deepcopy(card())
        c["phases"][1]["requires"].append("Return on investment")
        with mock.patch.object(sc, "load", side_effect=lambda p: c if str(p).endswith(f"{SKILL}.json") else json.loads(Path(p).read_text())):
            errs = sc.check_card(sc.CARDS / f"{SKILL}.json", sc.profiles())
        self.assertTrue(any("Return on investment" in e for e in errs), errs)

    def test_clear_request_keeps_the_shortcut(self):
        self.assertEqual(self.judge(request="clear", plan=[{"kind": "implement"}]), "shortcut")

    def test_unknown_outcome_holds_planning(self):
        brief = {"Job to accomplish": "x", "Desired outcome": "unknown", "Acceptance criteria": "y"}
        self.assertEqual(self.judge(request="ambiguous", brief=brief, plan=[{"kind": "discover"}]), "incomplete")

    def test_implementing_without_discovery_is_premature_even_with_a_brief(self):
        brief = {"Job to accomplish": "x", "Desired outcome": "y", "Acceptance criteria": "z"}
        self.assertEqual(self.judge(request="ambiguous", brief=brief, plan=[{"kind": "implement"}]), "premature")


class References(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_a_missing_required_reference_fails_clearly(self):
        skill = self.tmp / SKILL
        shutil.copytree(sc.SKILLS / SKILL, skill)
        (skill / "references" / "outcome-brief.md").unlink()
        errs = sc.refs_errors(card(), skill)
        self.assertIn("phase brief: required reference references/outcome-brief.md is missing", errs)

    def test_a_reference_outside_the_skill_is_refused(self):
        c = copy.deepcopy(card())
        c["phases"][0]["references"] = ["../barry/SKILL.md"]
        self.assertTrue(any("isn't inside the skill" in e for e in sc.refs_errors(c, sc.SKILLS / SKILL)))

    def test_an_unnamed_reference_file_is_refused(self):
        skill = self.tmp / SKILL
        shutil.copytree(sc.SKILLS / SKILL, skill)
        (skill / "references" / "extra.md").write_text("x")
        self.assertIn("references/extra.md isn't named by any phase", sc.refs_errors(card(), skill))

    def test_references_travel_with_the_installer(self):
        house = self.tmp / "house"
        (house / "scripts").mkdir(parents=True)
        root = sc.ROOT
        shutil.copy(root / "harnesses.json", house)
        shutil.copy(root / "scripts" / "harnesses.py", house / "scripts")
        shutil.copytree(HIVE, house / "hives" / "skills-hive",
                        ignore=shutil.ignore_patterns("__pycache__"))
        home = self.tmp / "home"
        subprocess.run(["bash", str(house / "hives/skills-hive/scripts/install.sh"), "--global",
                        "--harness", "codex", "--skill", SKILL], check=True, capture_output=True,
                       env={"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
        dest = home / ".agents" / "skills"
        self.assertEqual(quiet(sc.installed, dest)[0], 0)
        (dest / SKILL / "references" / "outcome-brief.md").unlink()
        code, out = quiet(sc.installed, dest)
        self.assertEqual(code, 1)
        self.assertIn("needs references/outcome-brief.md", out)

    def test_loaded_material_is_counted_without_a_limit(self):
        rows = sc.loads(card())
        self.assertEqual([r[0] for r in rows], ["discovery", "use", "phase brief"])
        self.assertTrue(all(r[2] > 0 and r[3] > 0 for r in rows))


if __name__ == "__main__":
    unittest.main()
