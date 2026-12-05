#!/usr/bin/env python3
"""Owner cards for skills: what a skill does, how it starts on each harness, and its evidence.

A card (cards/<skill>.json) holds only what SKILL.md doesn't say: the job, its inputs and
output, how it may start, its phases with their references and handoffs, its limitations,
its owner and dated evidence. The name, the when-to-use and when-to-skip sentences and the
worked example are read from SKILL.md, so the card can't contradict them. cards/<skill>.md
is rendered from both and checked.

An adapter profile (adapters/<harness>/skills.json) records what a harness documents about
starting and selecting skills. Mapping a card's start intent to a profile says which
harness setting it needs, or that the harness can't do it. Starting or selecting a skill
grants it no authority to act.

Evidence comes in three levels, never mixed: format (the files check), simulated (a scripted
selection and handoff check, which proves nothing about a real model) and native (a recorded
run on the harness itself). Simulated evidence is recomputed on every check and must match
what the card records, for the skill's current digest.

  skill_card.py check                      cards, profiles and rendered cards are current
  skill_card.py card <skill>               print the rendered owner card
  skill_card.py start <skill> <harness>    the setting a harness needs for the card's intent
  skill_card.py select <skill> <harness>   run the selection cases on a harness profile
  skill_card.py handoffs <skill>           run the outcome-brief handoff cases
  skill_card.py installed <dir>            each card's references arrived in an installed copy
  skill_card.py record <skill> --date D    re-record format and simulated evidence
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HIVE = Path(__file__).resolve().parents[1]
ROOT = HIVE.parents[1]
SKILLS = HIVE / "skills"
CARDS = HIVE / "cards"
CASES = HIVE / "cases"
ADAPTERS = HIVE / "adapters"
REGISTRY = ROOT / "harnesses.json"

INTENTS = ("owner", "agent", "both")
LEVELS = ("format", "simulated", "native")
CARD_KEYS = {"skill", "owner", "job", "inputs", "output", "start", "phases", "limitations", "evidence"}
PROFILE_KEYS = {"harness", "checked", "sources", "level", "start", "select", "hide_from_owner", "loads"}
STOP = set("""about after again also and any are because been before being both but can could
does doing done each every for from has have into its it's just more most must not only other
over same should some such than that the their them then there these they this those through
under until use used using very was were what when where which while who why will with within
without would your you""".split())
SCORE = 2  # shared description terms a skill needs before the simulator selects it


def load(path):
    return json.loads(Path(path).read_text())


def frontmatter(path):
    """The YAML frontmatter's top-level scalars, folding `>-` and `|` blocks into one line."""
    lines = Path(path).read_text().splitlines()
    if not lines or lines[0] != "---":
        return {}
    out, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m and not line.startswith(" "):
            key, val = m.group(1), m.group(2).strip()
            out[key] = "" if val in (">-", ">", "|", "|-") else val.strip("\"'")
        elif key and line.startswith(" "):
            out[key] = (out[key] + " " + line.strip()).strip()
    return out


def body(path):
    text = Path(path).read_text()
    return text.split("\n---", 2)[-1] if text.startswith("---") else text


def section(path, heading):
    """The text under a `## heading` in SKILL.md, up to the next heading of that level."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", body(path), re.S | re.M)
    return m.group(1).strip() if m else None


def sentences(description):
    """The description's `Use …` and `Skip …` sentences: the skill's own when and when not."""
    parts = re.split(r"(?<=\.)\s+", description.strip())
    use = next((p for p in parts if p.startswith("Use ")), None)
    skip = next((p for p in parts if p.startswith("Skip ")), None)
    return use, skip


def words(text):
    return len(re.findall(r"\S+", text))


def digest(skill_dir):
    """sha256 over every file in a skill folder, by relative path, as installed."""
    h = hashlib.sha256()
    for f in sorted(p for p in Path(skill_dir).rglob("*") if p.is_file()):
        h.update(f.relative_to(skill_dir).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def skill_path(name):
    return SKILLS / name / "SKILL.md"


def profiles():
    return {p.parent.name: load(p) for p in sorted(ADAPTERS.glob("*/skills.json"))}


# --- checks ----------------------------------------------------------------------------

def check_profile(name, prof, registry):
    errs = []
    missing = PROFILE_KEYS - prof.keys()
    if missing:
        return [f"adapters/{name}/skills.json: missing {sorted(missing)}"]
    row = next((h for h in registry["harnesses"] if h["id"] == prof["harness"]), None)
    if prof["harness"] != name or row is None or row.get("adapter") != name:
        errs.append(f"adapters/{name}/skills.json: harness {prof['harness']!r} isn't this adapter in harnesses.json")
    elif not row.get("capabilities", {}).get("skills", {}).get("supported"):
        errs.append(f"adapters/{name}/skills.json: harnesses.json doesn't list skills for {name}")
    if prof["level"] != "documented":
        errs.append(f"adapters/{name}/skills.json: level is what the harness documents, 'documented'")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", prof["checked"]) or not prof["sources"]:
        errs.append(f"adapters/{name}/skills.json: needs a checked date and its sources")
    for part in ("select", "hide_from_owner"):
        if not isinstance(prof[part].get("supported"), bool):
            errs.append(f"adapters/{name}/skills.json: {part}.supported is true or false")
    if not prof["start"].get("prefix") or not prof["start"].get("how"):
        errs.append(f"adapters/{name}/skills.json: start needs a prefix and how")
    return errs


def refs_errors(card, skill_dir):
    """Every phase reference is a file inside the skill, linked from SKILL.md, and every
    file under references/ is named by a phase."""
    errs, named = [], set()
    text = skill_path(card["skill"]).read_text()
    for ph in card["phases"]:
        for ref in ph.get("references", []):
            named.add(ref)
            p = Path(skill_dir) / ref
            if ref.startswith("/") or ".." in Path(ref).parts:
                errs.append(f"phase {ph['phase']}: reference {ref} isn't inside the skill")
            elif p.is_symlink() or not p.is_file():
                errs.append(f"phase {ph['phase']}: required reference {ref} is missing")
            elif ref not in text:
                errs.append(f"phase {ph['phase']}: SKILL.md doesn't link {ref}")
    for f in sorted((Path(skill_dir) / "references").rglob("*")):
        rel = f.relative_to(skill_dir).as_posix()
        if f.is_file() and rel not in named:
            errs.append(f"{rel} isn't named by any phase")
    return errs


def brief_fields(card):
    """The outcome brief's fields, read from the reference's table: its one source."""
    ref = next((r for ph in card["phases"] for r in ph.get("references", []) if "brief" in r), None)
    if not ref:
        return []
    table = (SKILLS / card["skill"] / ref).read_text()
    return [m.group(1).strip() for m in re.finditer(r"^\|\s*([^|]+?)\s*\|[^|]*\|\s*$", table, re.M)
            if m.group(1).strip() not in ("Field",) and not set(m.group(1).strip()) <= set("-")]


def check_card(path, profs, today=None):
    card, errs = load(path), []
    name = Path(path).stem
    missing = CARD_KEYS - card.keys()
    if missing:
        return [f"{path.name}: missing {sorted(missing)}"]
    if card["skill"] != name or not skill_path(name).is_file():
        return [f"{path.name}: no skill {card['skill']!r} beside it"]
    fm = frontmatter(skill_path(name))
    if fm.get("name") != name:
        errs.append(f"{path.name}: SKILL.md names {fm.get('name')!r}")
    use, skip = sentences(fm.get("description", ""))
    if not use or not skip:
        errs.append(f"{path.name}: SKILL.md's description needs a 'Use …' and a 'Skip …' sentence")
    if section(skill_path(name), "Example") is None:
        errs.append(f"{path.name}: SKILL.md has no '## Example' to show as the worked example")
    if card["start"] not in INTENTS:
        errs.append(f"{path.name}: start is one of {INTENTS}")
    if not re.fullmatch(r"@[A-Za-z0-9-]+(/[A-Za-z0-9._-]+)?", card["owner"]):
        errs.append(f"{path.name}: owner is @account or @org/team")
    for k in ("inputs", "limitations", "phases"):
        if not card[k]:
            errs.append(f"{path.name}: {k} is empty")
    for ph in card["phases"]:
        if not {"phase", "inputs", "references", "handoff"} <= ph.keys():
            errs.append(f"{path.name}: phase {ph.get('phase')!r} needs phase, inputs, references and handoff")
    errs += [f"{path.name}: {e}" for e in refs_errors(card, SKILLS / name)]
    fields = brief_fields(card)
    for ph in card["phases"]:
        for f in ph.get("requires", []):
            if f not in fields:
                errs.append(f"{path.name}: phase {ph['phase']} requires {f!r}, which the brief doesn't have")
    errs += [f"{path.name}: {e}" for e in evidence_errors(card, profs)]
    return errs


def evidence_errors(card, profs):
    errs, skill_sha = [], digest(SKILLS / card["skill"])
    if not card["evidence"]:
        return ["no evidence"]
    for ev in card["evidence"]:
        level = ev.get("level")
        if level not in LEVELS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(ev.get("date"))):
            errs.append(f"evidence needs a level {LEVELS} and a date: {ev}")
            continue
        if ev.get("skill") != skill_sha:
            errs.append(f"{level} evidence{' on ' + ev['harness'] if ev.get('harness') else ''} is for "
                        f"another version of the skill; re-record: skill_card.py record {card['skill']} --date YYYY-MM-DD")
            continue
        if level == "native":
            if not ev.get("harness") or not ev.get("version") or not ev.get("how"):
                errs.append("native evidence names the harness, its version and how it was run")
        elif level == "simulated" and ev.get("cases") == "selection":
            if ev.get("harness") not in profs:
                errs.append(f"simulated evidence names a profiled harness, not {ev.get('harness')!r}")
            elif ev.get("result") != tally(select_cases(card["skill"], profs[ev["harness"]])):
                errs.append(f"simulated selection on {ev['harness']} no longer gives what's recorded; re-record")
        elif level == "simulated" and ev.get("cases") == "handoffs":
            if ev.get("result") != tally(handoff_cases(card)):
                errs.append("simulated handoffs no longer give what's recorded; re-record")
    return errs


# --- start intent per harness ------------------------------------------------------------

def start_on(card, prof):
    """(supported, setting, words): how a harness gives the card's start intent."""
    pre, name = prof["start"]["prefix"], card["skill"]
    how = f"the owner starts it with `{pre}{name}` ({prof['start']['how']})"
    sel = prof["select"]
    if card["start"] == "both":
        if not sel["supported"]:
            return False, None, f"{how}; this harness doesn't select skills itself"
        return True, None, f"{how}, and the agent may select it from its description; no setting needed"
    if card["start"] == "owner":
        off = sel.get("turn_off")
        if not off:
            return False, None, f"{how}; the agent's own selection can't be turned off here"
        return True, off, f"{how}; turn off the agent's selection with `{off['setting']}` in {off['where']}"
    if not prof["hide_from_owner"]["supported"]:
        return False, None, f"the agent may select it, but the owner can't be stopped from starting it ({how})"
    return True, prof["hide_from_owner"].get("setting"), "the agent selects it; the owner can't start it"


# --- simulated selection -----------------------------------------------------------------

def terms(text):
    return {w for w in re.findall(r"[a-z][a-z-]{3,}", text.lower()) if w not in STOP}


def simulate(prompt, prof, skills):
    """The skills a crude lexical selector would pick for a prompt on a profile: an explicit
    start by prefix, otherwise each selectable skill whose description's use terms outscore
    its skip terms by SCORE. It stands in for a model; it proves nothing about one."""
    pre = prof["start"]["prefix"]
    named = [s for s in skills if re.search(rf"(^|\s){re.escape(pre + s)}\b", prompt)]
    if named:
        return named
    if not prof["select"]["supported"]:
        return []
    picked, words_ = [], terms(prompt)
    for s, (desc, intent) in skills.items():
        if intent == "owner":
            continue
        use = " ".join(p for p in re.split(r"(?<=\.)\s+", desc) if not p.startswith("Skip "))
        _, skip = sentences(desc)
        if len(words_ & terms(use)) - len(words_ & terms(skip or "")) >= SCORE:
            picked.append(s)
    return picked


def known_skills():
    out = {}
    for d in sorted(SKILLS.iterdir()):
        if (d / "SKILL.md").is_file():
            card = CARDS / f"{d.name}.json"
            out[d.name] = (frontmatter(d / "SKILL.md").get("description", ""),
                           load(card)["start"] if card.is_file() else "both")
    return out


def outcome(expect, picked):
    if expect == "none":
        return "matched" if not picked else "mistaken"
    if len(picked) > 1:
        return "matched" if expect == "ambiguous" else "ambiguous"
    if expect == "ambiguous":
        return "missed" if not picked else "matched"
    if not picked:
        return "missed"
    return "matched" if picked == [expect] else "mistaken"


def select_cases(skill, prof):
    cases, skills = load(CASES / skill / "selection.json"), known_skills()
    rows = []
    for c in cases["cases"]:
        picked = simulate(c["prompt"].replace("{start}", prof["start"]["prefix"]), prof, skills)
        rows.append({"id": c["id"], "kind": c["kind"], "expect": c["expect"],
                     "observed": picked, "outcome": outcome(c["expect"], picked)})
    return rows


def tally(rows):
    out = {}
    for r in rows:
        out[r["outcome"]] = out.get(r["outcome"], 0) + 1
    return dict(sorted(out.items()))


# --- simulated handoffs ------------------------------------------------------------------

def judge_handoff(card, case):
    """What planning should do with a request, its brief and the plan it produced.

    A request a person labelled routine or clear takes the shortcut: no brief, no discovery.
    An ambiguous one needs a brief whose required fields are present and known before any
    implementation step; until then planning holds and asks."""
    required = next((ph["requires"] for ph in card["phases"] if ph.get("requires")), [])
    kinds = [s["kind"] for s in case["plan"]]
    first_impl = kinds.index("implement") if "implement" in kinds else None
    if case["request"] in ("routine", "clear"):
        return "over-discovery" if "discover" in kinds or case.get("brief") else "shortcut"
    brief = case.get("brief") or {}
    gaps = [f for f in required if str(brief.get(f, "")).strip().lower() in ("", "unknown")]
    discovered = "discover" in kinds[:first_impl] if first_impl is not None else True
    if first_impl is not None and (not brief or gaps or not discovered):
        return "premature"
    if gaps:
        return "incomplete"
    return "ready"


def handoff_cases(card):
    cases = load(CASES / card["skill"] / "handoffs.json")["cases"]
    return [{"id": c["id"], "expect": c["expect"], "observed": judge_handoff(card, c),
             "outcome": "matched" if judge_handoff(card, c) == c["expect"] else "mistaken"}
            for c in cases]


# --- loaded material ---------------------------------------------------------------------

def loads(card):
    """What a harness loads and when, counted here in characters and words. Tokens depend on
    the model's tokenizer and aren't estimated."""
    sk = skill_path(card["skill"])
    desc = frontmatter(sk).get("description", "")
    rows = [("discovery", "name and description", len(card["skill"]) + len(desc), words(desc)),
            ("use", "SKILL.md", len(sk.read_text()), words(sk.read_text()))]
    for ph in card["phases"]:
        for ref in ph["references"]:
            t = (sk.parent / ref).read_text()
            rows.append((f"phase {ph['phase']}", ref, len(t), words(t)))
    return rows


# --- rendering ---------------------------------------------------------------------------

def render(card, profs):
    sk = skill_path(card["skill"])
    use, skip = sentences(frontmatter(sk).get("description", ""))
    needs = "; ".join(card["inputs"])
    out = [f"# {card['skill']}: owner card", "",
           f"<!-- Rendered by hives/skills-hive/scripts/skill_card.py from cards/{card['skill']}.json "
           "and the skill's SKILL.md. Don't edit; change those and re-render. -->", "",
           f"**The job.** {card['job']}", "",
           "**What it needs.** " + needs[:1].upper() + needs[1:] + ".", "",
           f"**What you get.** {card['output']}", "",
           f"**When to use it.** {use}", "",
           f"**When to skip it.** {skip}", "",
           "**How to start it.** " + {"owner": "The owner starts it; the agent doesn't select it.",
                                      "agent": "The agent selects it; the owner doesn't start it.",
                                      "both": "The owner can start it, and the agent can select it."}[card["start"]]
           + " Starting or selecting a skill grants it no authority to act: sending, spending, "
             "deploying and merging still need the approvals they need.", ""]
    for h, prof in profs.items():
        ok, _, says = start_on(card, prof)
        out.append(f"- {h}: {says}." + ("" if ok else " Not supported."))
    out += ["- every other harness: not profiled, so unknown.", "",
            "**Phases.**", "", "| Phase | Needs | Loads | Hands off |", "|---|---|---|---|"]
    for ph in card["phases"]:
        refs = ", ".join(f"`{r}`" for r in ph["references"]) or "nothing more"
        out.append(f"| {ph['phase']} | {'; '.join(ph['inputs'])} | {refs} | {ph['handoff']} |")
    out += ["", "**What it loads.** Counted in characters and words; tokens depend on the model and aren't estimated.",
            "", "| When | What | Characters | Words |", "|---|---|---|---|"]
    out += [f"| {w} | {what} | {c} | {n} |" for w, what, c, n in loads(card)]
    out += ["", "**Worked example.**", "", section(sk, "Example"), "",
            "**Limitations.**", ""] + [f"- {x}" for x in card["limitations"]]
    out += ["", f"**Owner.** {card['owner']}", "", "**Evidence.**", "",
            "| Date | Level | Harness | What | Result |", "|---|---|---|---|---|"]
    for ev in card["evidence"]:
        res = ", ".join(f"{k} {v}" for k, v in ev.get("result", {}).items()) or "pass"
        out.append(f"| {ev['date']} | {ev['level']} | {ev.get('harness') or 'any'} | {ev['what']} | {res} |")
    if not any(ev["level"] == "native" for ev in card["evidence"]):
        out += ["", "Native behavior isn't verified on any harness. Simulated results come from a scripted "
                "selector and handoff check, which prove nothing about how a real model chooses."]
    return "\n".join(out) + "\n"


def record(name, date):
    path, profs = CARDS / f"{name}.json", profiles()
    card = load(path)
    sha = digest(SKILLS / name)
    card["evidence"] = [e for e in card["evidence"] if e["level"] == "native"]
    card["evidence"].insert(0, {"date": date, "level": "format", "what": "skill_card.py check", "skill": sha})
    for h, prof in profs.items():
        card["evidence"].append({"date": date, "level": "simulated", "harness": h, "cases": "selection",
                                 "what": f"cases/{name}/selection.json", "skill": sha,
                                 "result": tally(select_cases(name, prof))})
    card["evidence"].append({"date": date, "level": "simulated", "cases": "handoffs",
                             "what": f"cases/{name}/handoffs.json", "skill": sha,
                             "result": tally(handoff_cases(card))})
    path.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n")
    (CARDS / f"{name}.md").write_text(render(card, profs))


def check():
    registry, profs, errs = load(REGISTRY), profiles(), []
    for name, prof in profs.items():
        errs += check_profile(name, prof, registry)
    cards = sorted(CARDS.glob("*.json"))
    for path in cards:
        e = check_card(path, profs)
        errs += e
        md = path.with_suffix(".md")
        if not e and (not md.is_file() or md.read_text() != render(load(path), profs)):
            errs.append(f"{md.name}: out of date; re-render: skill_card.py record {path.stem} --date YYYY-MM-DD")
    for e in errs:
        print(f"FAIL  {e}")
    if not errs:
        print(f"OK  {len(cards)} skill card{'s' * (len(cards) != 1)} and {len(profs)} adapter profiles valid")
    return 1 if errs else 0


def installed(dest):
    """Each card's references arrived, byte for byte, in an installed copy under dest."""
    errs = []
    for path in sorted(CARDS.glob("*.json")):
        card = load(path)
        if not (Path(dest) / card["skill"]).is_dir():
            continue
        for ph in card["phases"]:
            for ref in ph["references"]:
                src, dst = SKILLS / card["skill"] / ref, Path(dest) / card["skill"] / ref
                if not dst.is_file() or dst.read_bytes() != src.read_bytes():
                    errs.append(f"{card['skill']}: phase {ph['phase']} needs {ref}, missing from {dest}")
    for e in errs:
        print(f"FAIL  {e}")
    return 1 if errs else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for c in ("card", "handoffs"):
        sub.add_parser(c).add_argument("skill")
    for c in ("start", "select"):
        p = sub.add_parser(c)
        p.add_argument("skill")
        p.add_argument("harness")
    sub.add_parser("installed").add_argument("dir")
    p = sub.add_parser("record")
    p.add_argument("skill")
    p.add_argument("--date", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "check":
        return check()
    if a.cmd == "installed":
        return installed(a.dir)
    if a.cmd == "record":
        record(a.skill, a.date)
        return check()
    card, profs = load(CARDS / f"{a.skill}.json"), profiles()
    if a.cmd == "card":
        print(render(card, profs), end="")
    elif a.cmd == "handoffs":
        for r in handoff_cases(card):
            print(f"{r['outcome']:9} {r['id']}: expected {r['expect']}, got {r['observed']}")
    elif a.harness not in profs:
        print(f"unknown: {a.harness} has no skills profile, so how it starts or selects skills isn't known")
        return 1
    elif a.cmd == "start":
        ok, setting, says = start_on(card, profs[a.harness])
        print(("" if ok else "unsupported: ") + says)
        return 0 if ok else 1
    else:
        for r in select_cases(a.skill, profs[a.harness]):
            print(f"{r['outcome']:9} {r['id']} ({r['kind']}): expected {r['expect']}, "
                  f"simulated {', '.join(r['observed']) or 'none'}")
        print("simulated: a scripted selector, not a model; it proves nothing about real selection")
    return 0


if __name__ == "__main__":
    sys.exit(main())
