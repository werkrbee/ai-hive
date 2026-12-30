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
    disagrees says it differs. leftOut names text that belongs in a total and was given, but
    couldn't be read, or that wasn't given although the provider's total is higher: the total is
    then at least that much. An API nobody has read the rules of
    gets no detail and no total. When documented is False, another publisher's model answered
    through Chat Completions: its two totals are kept, marked unconfirmed, and its parts aren't
    sorted into them."""
    rule = APIS.get(api)
    if not documented and api != "openai-chat-completions":
        raise ContractError("only Chat Completions has a rule for another publisher's counts")
    out = {"detail": None, "total": None, "providerTotal": None, "disagrees": False, "leftOut": [],
           "unconfirmed": False, "missing": dict.fromkeys(PARTS, "not-collected")}
    if rule is None:
        return out
    given = {part: dig(usage, rule[part]) for part in PARTS}
    totals = {side: count(dig(usage, rule[side])) for side in ("input", "output")}
    own, extra = count(dig(usage, rule["total"])), dig(usage, rule.get("extra"))
    missing = {p: "not-exposed" if v is None else "not-collected" for p, v in given.items()
               if count(v) is None or not documented}
    out.update(missing=missing, providerTotal=own)
    if None in totals.values():
        return out
    left_out = ["extra"] if extra is not None and count(extra) is None else []
    totals["input"] += count(extra) or 0
    for part in rule["beside"]:
        totals["output" if part == "reasoning" else "input"] += count(given[part]) or 0
        left_out += [part] if missing.get(part) == "not-collected" else []
    kept = {p: v for p, v in given.items() if p not in missing}
    for side, names in (("input", ("cacheRead", "cacheWrite")), ("output", ("reasoning",))):
        if sum(kept.get(p, 0) for p in names) > totals[side]:  # parts can't be larger than their total
            for p in names:
                if kept.pop(p, None) is not None:
                    missing[p] = "not-collected"
    total = totals["input"] + totals["output"]
    if own is not None and own > total:
        left_out += ["extra"] if rule.get("extra") and extra is None else []
        left_out += [p for p in rule["beside"] if missing.get(p) == "not-exposed"]
    return {**out, "detail": {**totals, **kept}, "total": total, "disagrees": own is not None and own != total,
            "leftOut": left_out, "unconfirmed": not documented}


def rate_card(counted, price):
    """Use times price. price gives dollars per million for new, cacheRead, cacheWrite and
    output. unpriced lists the kinds of token used that have no price: the figure is then what
    is known, not a total. unsure lists the parts whose size isn't known: cached text was then
    charged as new input, and text left out of a total wasn't charged at all."""
    d = counted["detail"]
    if d is None or price is None:
        return {"usd": None, "unpriced": ["all"], "unsure": []}
    use = {"cacheRead": d.get("cacheRead", 0), "cacheWrite": d.get("cacheWrite", 0), "output": d["output"]}
    use["new"] = d["input"] - use["cacheRead"] - use["cacheWrite"]
    unpriced = sorted(k for k, n in use.items() if n and k not in price)
    usd = sum(Decimal(n) * price[k] / MILLION for k, n in use.items() if k in price)
    cached = {p for p in ("cacheRead", "cacheWrite") if p in counted["missing"]}
    return {"usd": usd, "unpriced": unpriced, "unsure": sorted(cached | set(counted["leftOut"]))}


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
    """What these lines cost: the known subtotal, the most it could be, and what is missing. The
    kinds of cost describe the same spending, so one replaces another and is never added to it:
    an invoice comes before what the provider stated, and that before the rate card. difference
    is the replacements less the figures they replaced, or None when there was nothing to
    compare. An invoice that also covers lines out of view can't be split without a rule, so it
    is only listed."""
    each, lines, records = costs(lines, records), one_each(lines, "line"), one_each(records, "record").values()
    out = {"notSplit": [], "units": {}}
    now, kind, gaps = {i: usd for i, (usd, _) in each.items()}, dict.fromkeys(lines, "rate-card"), []
    bills = Decimal(0)
    for r in records:
        if r["kind"] != "invoice" or not set(r["lines"]) & set(lines):
            continue
        if set(r["lines"]) - set(lines):
            out["notSplit"].append(r["id"])
            continue
        if any(kind[i] == "invoiced" for i in r["lines"]):
            raise ContractError(f"{r['id']} bills a line another invoice already bills")
        ours = [now[i] for i in r["lines"]]
        gaps.append(None if None in ours else Decimal(r["usd"]) - sum(ours))
        kind.update(dict.fromkeys(r["lines"], "invoiced"))
        bills += Decimal(r["usd"])
    for r in records:
        if r["kind"] != "provider-stated" or kind.get(r["line"]) in (None, "invoiced"):
            continue
        if kind[r["line"]] == "provider-stated":
            raise ContractError(f"{r['id']} states a cost for {r['line']}, which already has a stated one")
        gaps.append(None if now[r["line"]] is None else Decimal(r["usd"]) - now[r["line"]])
        now[r["line"]], kind[r["line"]] = Decimal(r["usd"]), "provider-stated"
    known = {i: usd for i, usd in now.items() if usd is not None and kind[i] != "invoiced"}
    out["known"] = bills + sum(known.values(), Decimal(0))
    out["difference"] = None if not gaps or None in gaps else sum(gaps)
    out["missing"] = sorted(i for i, usd in now.items() if usd is None and kind[i] != "invoiced")
    limits = [each[i][1] for i in out["missing"]]
    out["atMost"] = None if None in limits else out["known"] + sum(limits, Decimal(0))
    used = {kind[i] for i in lines if i not in out["missing"]}
    out["kinds"] = [k for k in ("invoiced", "provider-stated", "rate-card") if k in used]
    for line in lines.values():
        for unit, n in line.get("units", {}).items():  # kept in its own unit, never as tokens or dollars
            out["units"][unit] = out["units"].get(unit, 0) + n
    out["complete"] = not out["missing"]
    return out


def job(name, lines, steps=(), records=()):
    """A job with every helper under it, each line added once. A job's parent is known once any
    of its lines names it. A step that called a helper says where its cost is recorded and
    carries no figure of its own."""
    family, parents = {name}, {}
    for line in lines:
        if line.get("parent") and parents.setdefault(line["job"], line["parent"]) != line["parent"]:
            raise ContractError(f"{line['job']} names two different parents")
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
    """Known cost by one attribution field, before any invoice, and the lines whose cost isn't
    known. What doesn't name the field is unattributed, not dropped."""
    each, out = costs(lines, records), {}
    for line in one_each(lines, "line").values():
        usd = each[line["id"]][0]
        if usd is not None:
            who = line.get(field, "unattributed")
            out[who] = out.get(who, Decimal(0)) + usd
    return out, sorted(i for i, (usd, _) in each.items() if usd is None)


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


def amounts(part):
    """A part's use by unit: tokens, and the product's or a person's own unit."""
    own = part.get("units")
    return {**({"tokens": part["tokens"]} if "tokens" in part else {}), **({own["unit"]: own} if own else {})}


def forecast(f):
    """A forecast's own figures: known parts added up, parts with no cost named, and a warning
    when the high figure passes the budget. If only use can be estimated, only use is given. With
    neither there is no estimate, never the reservation in its place."""
    parts, use = f.get("parts", []), {}
    for p in parts:
        for ranges in (p.get("usd"), *amounts(p).values()):
            if ranges and not ranges["low"] <= ranges["likely"] <= ranges["high"]:
                raise ContractError(f"{p['name']}: low, likely and high are out of order")
        for unit, ranges in amounts(p).items():
            use[unit] = {k: use.get(unit, {}).get(k, 0) + ranges[k] for k in RANGE}
    known = [p for p in parts if p.get("usd")]
    out = {"unknown": [p["name"] for p in parts if not p.get("usd")], "use": use, "stops": False,
           "budget": f.get("budgetUsd"), "reservation": f.get("reservedUsd"), "usd": None, "mayPassBudget": None}
    if not known:
        if not use and not f.get("whyNone"):
            raise ContractError("a forecast with no estimate must say why")
        return {**out, "label": "use only" if use else "no estimate"}
    usd = {k: sum((Decimal(p["usd"][k]) for p in known), Decimal(0)) for k in RANGE}
    return {**out, "label": "known parts" if out["unknown"] else "total", "usd": usd,
            "mayPassBudget": f.get("budgetUsd") is not None and usd["high"] > f["budgetUsd"]}


def revise(revisions, new, ended=False):
    """The revisions with new added. The earlier ones stay exactly as they were."""
    if ended:
        raise ContractError("a forecast isn't revised once its job has ended")
    if not new.get("why"):
        raise ContractError("a revision says what changed and why")
    return [*revisions, new]


def compare(f, actual):
    """One forecast against what happened, part by part: use first, then cost, each over only
    what both cover, with everything else named. While use or a cost that was forecast for a part
    that ran is still to come, the comparison is provisional. costUnknown is what ran with no
    cost on either side. The owner is told when the like-for-like cost, or everything the job is
    known to have cost, passes the high figure."""
    ours, theirs = {p["name"]: p for p in f["parts"]}, {p["name"]: p for p in actual["parts"]}
    if len(ours) < len(f["parts"]) or len(theirs) < len(actual["parts"]):
        raise ContractError("a part is listed twice")
    met = [n for n in ours if n in theirs]
    use, use_late, use_extra = {}, {}, {}
    for n in met:
        used = {**({"tokens": theirs[n]["tokens"]} if "tokens" in theirs[n] else {}), **theirs[n].get("units", {})}
        over = {unit: used[unit] - ranges["likely"] for unit, ranges in amounts(ours[n]).items() if unit in used}
        use.update({n: over} if over else {})
        for out, first, second in ((use_late, amounts(ours[n]), used), (use_extra, used, amounts(ours[n]))):
            out.update({n: sorted(set(first) - set(second))} if set(first) - set(second) else {})
    has = {n: (bool(ours[n].get("usd")), theirs[n].get("usd") is not None) for n in met}
    both = [n for n in met if has[n] == (True, True)]
    late = [n for n in met if has[n] == (True, False)]
    spent = sum((Decimal(theirs[n]["usd"]) for n in both), Decimal(0)) if both else None
    expect = {k: sum((Decimal(ours[n]["usd"][k]) for n in both), Decimal(0)) for k in RANGE}
    provisional = bool(actual.get("pending") or late or use_late)
    everything = sum((Decimal(p["usd"]) for p in theirs.values() if p.get("usd") is not None), Decimal(0))
    highs = [Decimal(p["usd"]["high"]) for p in ours.values() if p.get("usd")]
    past = bool(both) and spent > expect["high"] or bool(highs) and everything > sum(highs)
    return {"compared": both, "spent": spent, "overLikely": spent - expect["likely"] if both else None,
            "useOverLikely": use, "inside": expect["low"] <= spent <= expect["high"] if both else None,
            "tellOwner": past, "stops": False, "costNotRecorded": late,
            "costNotForecast": [n for n in met if has[n] == (False, True)],
            "costUnknown": [n for n, p in theirs.items() if p.get("usd") is None and n not in late],
            "useNotRecorded": use_late, "useNotForecast": use_extra,
            "notRecorded": sorted(n for n in ours if n not in theirs),
            "notForecast": sorted(n for n in theirs if n not in ours),
            "provisional": provisional, "costKind": actual["costKind"],
            "countsForNext": actual["outcome"] == "completed" and not provisional and bool(both or use)}


def likelihood(past, least):
    """How many similar jobs back a likelihood, or None when there are too few to give one."""
    good = [p for p in past if p["outcome"] == "completed"]
    return len(good) if len(good) >= least else None
