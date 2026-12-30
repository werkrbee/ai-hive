"""The accounting and forecast contracts' arithmetic (docs/ai-spend/), written out so that
tests can check it. Tests only: no program imports this, it reads no real ledger, and it isn't
the calculator, report or forecast that #570 and #350 will build. Those should give the same
answers for the made-up cases in fixtures/ai-spend/.

Money is Decimal, never a float. Standard library only.
"""
import json
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ai-spend"
MILLION = Decimal(1_000_000)
CENT = Decimal("0.01")
PARTS = ("cacheRead", "cacheWrite", "reasoning")


class ContractError(ValueError):
    """Records the contract says can't be added up as given."""


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"), parse_float=Decimal)


# ---- Tokens --------------------------------------------------------------------------------

# Where each documented API puts its counts, and which parts it reports beside a total
# rather than inside it. "extra" is input text that has its own count.
APIS = {
    "openai-responses": {
        "input": "input_tokens", "output": "output_tokens", "total": "total_tokens",
        "cacheRead": "input_tokens_details.cached_tokens", "cacheWrite": "input_tokens_details.cache_write_tokens",
        "reasoning": "output_tokens_details.reasoning_tokens", "beside": ()},
    "openai-chat-completions": {
        "input": "prompt_tokens", "output": "completion_tokens", "total": "total_tokens",
        "cacheRead": "prompt_tokens_details.cached_tokens", "cacheWrite": "prompt_tokens_details.cache_write_tokens",
        "reasoning": "completion_tokens_details.reasoning_tokens", "beside": ()},
    "anthropic-messages": {
        "input": "input_tokens", "output": "output_tokens", "total": None,
        "cacheRead": "cache_read_input_tokens", "cacheWrite": "cache_creation_input_tokens",
        "reasoning": "output_tokens_details.thinking_tokens", "beside": ("cacheRead", "cacheWrite")},
    "google-gemini": {
        "input": "promptTokenCount", "output": "candidatesTokenCount", "total": "totalTokenCount",
        "cacheRead": "cachedContentTokenCount", "cacheWrite": None, "reasoning": "thoughtsTokenCount",
        "extra": "toolUsePromptTokenCount", "beside": ("reasoning",)},
}


def dig(usage, path):
    for name in path.split(".") if path else ():
        usage = usage.get(name) if isinstance(usage, dict) else None
    return usage if path else None


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def tokens(api, usage, documented=True):
    """A provider's usage in the common form. detail holds the two totals and the parts inside
    them; missing says why a part isn't there; providerTotal is the provider's own, and
    disagrees says it differs. atLeast is true when a part that belongs in a total was given but
    couldn't be read. An API nobody has read the rules of gets no detail and no total. When
    documented is False, another publisher's model answered through a documented API: its two
    totals are kept, marked unconfirmed, and its parts aren't sorted into them."""
    rule = APIS.get(api)
    if rule is None:
        return {"detail": None, "total": None, "providerTotal": None, "disagrees": False, "atLeast": False,
                "unconfirmed": False, "missing": dict.fromkeys(PARTS, "not-collected")}
    given = {part: dig(usage, rule[part]) for part in PARTS}
    totals = {side: count(dig(usage, rule[side])) for side in ("input", "output")}
    extra = dig(usage, rule.get("extra"))
    missing = {p: "not-exposed" if v is None else "not-collected" for p, v in given.items()
               if count(v) is None or not documented}
    if None in totals.values():
        return {"detail": None, "total": None, "providerTotal": count(dig(usage, rule["total"])), "disagrees": False,
                "atLeast": False, "unconfirmed": False, "missing": missing}
    at_least = extra is not None and count(extra) is None
    totals["input"] += count(extra) or 0
    for part in rule["beside"]:
        totals["output" if part == "reasoning" else "input"] += count(given[part]) or 0
        at_least = at_least or missing.get(part) == "not-collected"
    kept = {p: v for p, v in given.items() if p not in missing}
    for side, names in (("input", ("cacheRead", "cacheWrite")), ("output", ("reasoning",))):
        if sum(kept.get(p, 0) for p in names) > totals[side]:  # parts can't be larger than their total
            for p in names:
                if kept.pop(p, None) is not None:
                    missing[p] = "not-collected"
    total, own = totals["input"] + totals["output"], count(dig(usage, rule["total"]))
    return {"detail": {**totals, **kept}, "total": total, "providerTotal": own,
            "disagrees": own is not None and own != total, "atLeast": at_least, "unconfirmed": not documented,
            "missing": missing}


def rate_card(counted, price):
    """Use times price. price gives dollars per million for new, cacheRead, cacheWrite and
    output. unpriced lists the kinds of token used that have no price: the figure is then what
    is known, not a total. unsure lists the parts whose size isn't known, so their tokens were
    charged as new input."""
    d = counted["detail"]
    if d is None or price is None:
        return {"usd": None, "unpriced": ["all"], "unsure": []}
    use = {"cacheRead": d.get("cacheRead", 0), "cacheWrite": d.get("cacheWrite", 0), "output": d["output"]}
    use["new"] = d["input"] - use["cacheRead"] - use["cacheWrite"]
    unpriced = sorted(k for k, n in use.items() if n and k not in price)
    usd = sum(Decimal(n) * price[k] / MILLION for k, n in use.items() if k in price)
    return {"usd": usd, "unpriced": unpriced,
            "unsure": sorted(p for p in ("cacheRead", "cacheWrite") if p in counted["missing"])}


# ---- What a job cost -----------------------------------------------------------------------

def one_each(items, what):
    """items by ID. The same record twice is one record; two that differ can't both be right."""
    out = {}
    for item in items:
        if out.setdefault(item["id"], item) != item:
            raise ContractError(f"two different {what}s are called {item['id']}")
    return out


def costs(lines, records=()):
    """Each line's cost after the companion records about it: (dollars or None, the most it could
    be or None). A late price fills a gap; only a correction, which names what it corrects, can
    replace a figure. Nothing given is changed."""
    lines, records = one_each(lines, "line"), one_each(records, "record")
    now, most, latest = {}, {}, {}
    for i, line in lines.items():
        if line.get("refusedUnbilled"):
            now[i] = most[i] = Decimal(0)
        elif line.get("usd") is not None:
            now[i] = most[i] = Decimal(line["usd"])
        else:
            now[i] = None
            most[i] = Decimal(line["reservedUsd"]) if "reservedUsd" in line else None
        latest[i] = i
    for r in records.values():
        if r["kind"] not in ("price", "correction") or r["line"] not in lines:
            continue
        i = r["line"]
        if r["kind"] == "price" and now[i] is not None:
            raise ContractError(f"{r['id']} prices {i}, which already has a cost; only a correction can change it")
        if r["kind"] == "correction" and (r["corrects"] != latest[i] or not r.get("why")):
            raise ContractError(f"{r['id']} must say why, and name the latest figure for {i}")
        now[i] = most[i] = Decimal(r["usd"])
        latest[i] = r["id"]
    return {i: (now[i], most[i]) for i in lines}


def account(lines, records=()):
    """What these lines cost: the known subtotal, the most it could be, and what is missing. An
    invoice that covers only lines in view replaces their figures and is never added to them. One
    that covers others too can't be split without a rule, so it is only listed."""
    each, lines = costs(lines, records), one_each(lines, "line")
    known = {i: usd for i, (usd, _) in each.items() if usd is not None}
    out = {"known": sum(known.values(), Decimal(0)), "difference": None, "kinds": [], "notSplit": [], "elsewhere": [],
           "units": {}}
    covered = set()
    for r in one_each(records, "record").values():
        if r["kind"] != "invoice" or not set(r["lines"]) & set(lines):
            continue
        if set(r["lines"]) - set(lines):
            out["notSplit"].append(r["id"])
            continue
        if set(r["lines"]) & covered:
            raise ContractError(f"{r['id']} bills a line another invoice already bills")
        covered |= set(r["lines"])
        ours = sum((known.pop(i, Decimal(0)) for i in r["lines"]), Decimal(0))
        out["difference"] = (out["difference"] or 0) + Decimal(r["usd"]) - ours
        out["known"] += Decimal(r["usd"]) - ours
    out["missing"] = sorted(i for i, (usd, _) in each.items() if usd is None and i not in covered)
    limits = [each[i][1] for i in out["missing"]]
    out["atMost"] = None if None in limits else out["known"] + sum(limits, Decimal(0))
    out["kinds"] = (["invoiced"] if covered else []) + (["rate-card"] if known else [])
    for line in lines.values():
        if "recordedIn" in line:
            raise ContractError(f"{line['id']} is a pointer, not a cost; give it as a step")
        for unit, n in line.get("units", {}).items():  # kept in its own unit, never as tokens or dollars
            out["units"][unit] = out["units"].get(unit, 0) + n
    out["complete"] = not out["missing"]
    return out


def job(name, lines, steps=(), records=()):
    """A job with every helper under it, each line added once. A step that called a helper says
    where its cost is recorded and carries no figure of its own."""
    family, parents = {name}, {line["job"]: line.get("parent") for line in lines}
    while True:
        more = {j for j, p in parents.items() if p in family} - family
        if not more:
            break
        family |= more
    for step in steps:
        if "usd" in step or step["recordedIn"] not in family:
            raise ContractError(f"step {step['step']} must point at a helper's own record, with no figure")
    return account([line for line in lines if line["job"] in family], records)


def share(total, uses=None, amounts=None):
    """total divided by recorded use, or by agreed amounts. Returns ({who: share}, left over).
    Shares are rounded down to the cent, so what doesn't divide is left over and shown."""
    total = Decimal(total)
    if uses is not None:
        claimed, all_use = {k: v for k, v in uses["by"].items()}, Decimal(uses["all"])
        if sum(claimed.values()) > all_use or all_use <= 0:
            raise ContractError("more use is claimed than was recorded")
        amounts = {k: (total * v / all_use).quantize(CENT, ROUND_DOWN) for k, v in claimed.items()}
    left = total - sum(amounts.values(), Decimal(0))
    if left < 0:
        raise ContractError("the shares come to more than the cost")
    return dict(amounts), left


def by(lines, field, records=()):
    """Known cost by one attribution field. What doesn't name it is unattributed, not dropped."""
    each, out = costs(lines, records), {}
    for line in one_each(lines, "line").values():
        usd = each[line["id"]][0]
        if usd is not None:
            who = line.get(field, "unattributed")
            out[who] = out.get(who, Decimal(0)) + usd
    return out


def passed_ceiling(lines, records, ceiling):
    """Whether what is now known passes a ceiling the ledger's own lines stayed under. The owner
    is told; the lines, and the ledger's own sum, stay as they were."""
    before = sum((Decimal(line.get("usd") or 0) for line in lines), Decimal(0))
    return before <= ceiling < account(lines, records)["known"]


def fact(line, name):
    """A fact about an old or new ledger line: (value, None), or (None, why it is missing)."""
    if name in line:
        return line[name], None
    if name in line.get("tokenDetail", {}):
        return line["tokenDetail"][name], None
    return None, line.get("missing", {}).get(name, "not-collected")


# ---- Forecasts -----------------------------------------------------------------------------

RANGE = ("low", "likely", "high")


def forecast(f):
    """A forecast's own figures: known parts added up, unknown parts named, and a warning when
    the high figure passes the budget. No supportable part means no estimate, never the
    reservation in its place."""
    parts = f.get("parts", [])
    for p in parts:
        for ranges in (p.get("usd"), p.get("units")):
            if ranges and not ranges["low"] <= ranges["likely"] <= ranges["high"]:
                raise ContractError(f"{p['name']}: low, likely and high are out of order")
    known = [p for p in parts if p.get("usd")]
    unknown = [p["name"] for p in parts if not p.get("usd")]
    out = {"unknown": unknown, "stops": False, "budget": f.get("budgetUsd"), "reservation": f.get("reservedUsd")}
    if not known:
        if not f.get("whyNone"):
            raise ContractError("a forecast with no estimate must say why")
        return {**out, "label": "no estimate", "usd": None, "mayPassBudget": None}
    usd = {k: sum((Decimal(p["usd"][k]) for p in known), Decimal(0)) for k in RANGE}
    return {**out, "label": "known parts" if unknown else "total", "usd": usd,
            "mayPassBudget": f.get("budgetUsd") is not None and usd["high"] > f["budgetUsd"]}


def revise(revisions, new, ended=False):
    """The revisions with new added. The earlier ones stay exactly as they were."""
    if ended:
        raise ContractError("a forecast isn't revised once its job has ended")
    if not new.get("why"):
        raise ContractError("a revision says what changed and why")
    return [*revisions, new]


def compare(f, actual):
    """One forecast against what happened, part by part, over only what both cover."""
    ours, theirs = {p["name"]: p for p in f["parts"]}, {p["name"]: p for p in actual["parts"]}
    both = [n for n in ours if ours[n].get("usd") and theirs.get(n, {}).get("usd") is not None]
    spent = sum((Decimal(theirs[n]["usd"]) for n in both), Decimal(0))
    expect = {k: sum((Decimal(ours[n]["usd"][k]) for n in both), Decimal(0)) for k in RANGE}
    use = {n: theirs[n]["tokens"] - ours[n]["tokens"]["likely"] for n in both
           if "tokens" in ours[n] and "tokens" in theirs[n]}
    return {"compared": both, "spent": spent, "overLikely": spent - expect["likely"], "useOverLikely": use,
            "inside": expect["low"] <= spent <= expect["high"], "tellOwner": spent > expect["high"], "stops": False,
            "notRecorded": sorted(n for n in ours if n not in theirs),
            "notForecast": sorted(n for n in theirs if n not in ours),
            "provisional": bool(actual.get("pending")), "costKind": actual["costKind"],
            "countsForNext": actual["outcome"] == "completed" and not actual.get("pending")}


def likelihood(past, least):
    """How many similar jobs back a likelihood, or None when there are too few to give one."""
    good = [p for p in past if p["outcome"] == "completed"]
    return len(good) if len(good) >= least else None
