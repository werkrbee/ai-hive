"""The privacy contract's access rules (docs/ai-spend/privacy.md), written out so that tests can
check them on made-up people. Tests only: no program imports this, it isn't a sign-in system or
an access control, and it protects nothing. The code that will (#350, #571) should give the same
answers for the cases in fixtures/ai-spend/privacy.json.

Standard library only.
"""
from datetime import date

REFUSED = "You don't have access to this, or it doesn't exist."
TOO_MANY = "This export has more rows than the limit. Narrow it and try again."
FIGURE = {"totals": "usd", "forecasts": "likelyUsd", "invoices": "billedUsd", "export": "usd"}
LOGGED = ("job", "jobs", "invoices", "export")  # and every refusal


class No(Exception):
    """The request isn't allowed. What it says goes to the person, so it gives nothing away."""


def decide(world, person, ask):
    """One request, in the contract's order. person comes from a verified sign-in; anything ask
    says about who is asking is ignored. If the check itself goes wrong, the answer is no."""
    grants, message = [], REFUSED
    try:
        if not all(world[part] for part in ("policy", "house", "areas", "grants", "jobs")):
            raise No(REFUSED)  # part of the check didn't load
        grants = [g for g in world["grants"] if g["who"] == person]
        for grant in grants:  # one role must allow the whole request; roles aren't pieced together
            if permitted(world, grant, ask):
                got = view(world, grant, ask)
                log = record(world, person, grant, "allowed") if ask["view"] in LOGGED else None
                return {"allowed": True, "message": None, "log": log, **got}
    except No as e:
        message = str(e)
    except Exception:
        pass
    return {"allowed": False, "message": message, "log": record(world, person, (grants or [{}])[0], "refused")}


def record(world, person, grant, decision):
    """What the log keeps: never what was asked for or shown."""
    world = world if isinstance(world, dict) else {}
    policy = world.get("policy") if isinstance(world.get("policy"), dict) else {}
    return {"who": person, "role": grant.get("role"), "scope": grant.get("scope"), "decision": decision,
            "policy": policy.get("version"), "at": world.get("now")}


def within(world, area, scope):
    while area is not None and area != scope:
        area = world["areas"][area]["in"]
    return area is not None


def everything(world, grant):
    """An auditor of the whole House, the only one who sees lines that name no customer."""
    return grant["role"] == "auditor" and grant["scope"] == world["house"]


def mine(world, grant, job):
    """A requester's own job, inside the scope their role is tied to. One that names no team
    can't be shown to be inside it."""
    return job["by"] == grant["who"] and bool(job["team"]) and within(world, job["team"], grant["scope"])


def year_after(day):
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 February
        return date(day.year + 1, 3, 1)


def permitted(world, grant, ask):
    """Whether this one role and scope cover all of the request."""
    role = world["policy"]["roles"][grant["role"]]
    if not role["jobs" if ask["view"] == "job" else ask["view"]]:
        return False
    if ask["view"] == "export" and not str(ask.get("purpose") or "").strip():
        return False
    if ask["view"] == "job":
        job = next((j for j in world["jobs"] if j["id"] == ask["job"]), None)
        if job is None:
            return False
        if role["reach"] == "own":
            return mine(world, grant, job)
        return within(world, job["team"], grant["scope"]) if job["team"] else everything(world, grant)
    if role["reach"] == "own":
        return not ask.get("areas")
    return bool(ask.get("areas")) and all(a in world["areas"] and within(world, a, grant["scope"]) for a in ask["areas"])


def view(world, grant, ask):
    """What a permitted request shows, less the fields and small groups its role can't see."""
    policy, role = world["policy"], world["policy"]["roles"][grant["role"]]
    jobs, unowned = [j for j in world["jobs"] if j["team"]], [j for j in world["jobs"] if not j["team"]]
    out = {"policy": policy["version"], "removed": [], "folded": []}
    hidden = bool(unowned)  # lines that name no customer, which this answer has to say it leaves out
    if ask["view"] == "job":
        jobs, unowned, hidden = [j for j in world["jobs"] if j["id"] == ask["job"]], [], False
    elif role["reach"] == "own":
        own = [j for j in world["jobs"] if j["by"] == grant["who"]]
        jobs = [j for j in own if mine(world, grant, j)]
        hidden = hidden or len(jobs) < len(own)  # their own, but outside the scope of this role
    if ask["view"] == "export":
        first, last = date.fromisoformat(ask["from"]), date.fromisoformat(ask["to"])
        if not first <= last < year_after(first):
            raise No(REFUSED)
        jobs, unowned = ([j for j in some if first <= date.fromisoformat(j["on"]) <= last] for some in (jobs, unowned))
    if ask["view"] in ("job", "jobs") or role[ask["view"]] == "jobs":
        if role["reach"] != "own" and ask["view"] != "job":
            jobs = [j for j in jobs if any(within(world, j["team"], a) for a in ask["areas"])]
            if everything(world, grant) and world["house"] in ask["areas"]:
                jobs, hidden = jobs + unowned, False
        fields = [f for f in policy["jobFields"] if f != "by" or role["whoAsked"]]
        out["rows"] = [{f: j[f] for f in fields if f in j} for j in jobs]
        out["removed"] = sorted({f for j in jobs for f in j} - set(fields))
    else:
        figure = FIGURE[ask["view"]]
        areas = ["own"] if role["reach"] == "own" else list(ask["areas"])
        if role["reach"] == "area" and not role["smallGroups"]:
            areas, out["folded"] = fold(world, grant["scope"], areas)
        out["rows"] = [{"area": a, "usd": sum(j[figure] for j in jobs if a == "own" or within(world, j["team"], a))}
                       for a in areas]
        if unowned and everything(world, grant):
            hidden = False
            out["rows"].append({"area": None, "usd": sum(j[figure] for j in unowned)})
    if ask["view"] == "export" and len(out["rows"]) > policy["exportRows"]:
        raise No(TOO_MANY)
    return {**out, "partial": hidden}


def fold(world, scope, wanted):
    """The areas to give a figure for, each one too small moved to the next level up, and which
    were moved. One with nowhere to go inside the scope gets no figure."""
    out, folded = [], []
    for area in wanted:
        at = area
        while at is not None and not alone(world, at):
            at = world["areas"][at]["in"]
            at = at if at is not None and within(world, at, scope) else None
        if at != area:
            folded.append(area)
        if at is not None and at not in out:
            out.append(at)
    return out, folded


def alone(world, area):
    """Whether area may have its own figure: enough people, not needed to hide a neighbour, and
    inside levels that all have figures of their own. Without the last, a hidden level could be
    added up from the areas inside it. The answer is the same whoever asks."""
    parent, least = world["areas"][area]["in"], world["policy"]["smallestGroup"]
    if members(world, area) < least:
        return False
    return parent is None or alone(world, parent) and area in shown(world, parent, least)


def members(world, area):
    """How many people could be behind an area's cost, as far as anyone knows: those in the
    smallest areas inside it. People in none of those don't count, because any cost of theirs is
    recorded on the wider area itself, where it may be one person's. Someone in two areas is
    counted in both, a limit the contract states: headcounts alone can't show it."""
    people = world["areas"][area]["people"] or 0
    inside = [a for a, v in world["areas"].items() if v["in"] == area]
    return min(people, sum(members(world, a) for a in inside)) if inside else people


def shown(world, parent, least):
    """Which areas directly inside parent may have their own figure. Taking those from the
    parent's own figure must not single out a small group: a hidden area, cost recorded on the
    parent itself (it may be one person's), or a few people in none of its areas. If there is
    one, the smallest areas are hidden too, until the hidden areas hold enough people. Every job
    counts, whatever dates were asked for, so that two requests can't be compared."""
    areas = world["areas"]
    size = {a: members(world, a) for a, v in areas.items() if v["in"] == parent}
    show = {a for a, n in size.items() if n >= least}
    rest = (areas[parent]["people"] or 0) - sum(areas[a]["people"] or 0 for a in size)
    direct = any(j["team"] == parent for j in world["jobs"])
    if len(show) < len(size) or direct or 0 < rest < least:
        while show and sum(n for a, n in size.items() if a not in show) < least:
            show.remove(min(show, key=lambda a: (size[a], a)))
    return show


def content(exception, product, who, field, today, policy):
    """Whether one field of content may be read. Off unless a current, complete exception names
    the product, the person and the field, and never for secrets or private reasoning."""
    try:
        needed = ("product", "why", "fields", "who", "removedFirst", "days", "approvedBy", "ends")
        return (all(exception.get(k) for k in needed) and set(exception["fields"]) <= set(policy["contentFields"])
                and 1 <= exception["days"] <= policy["contentDays"] and date.fromisoformat(today) <= date.fromisoformat(exception["ends"])
                and product == exception["product"] and who in exception["who"] and field in exception["fields"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def cell(value):
    """A text cell for a spreadsheet, written so that it can't run as a formula."""
    text = str(value)
    return "'" + text if text.lstrip()[:1] in ("=", "+", "-", "@") or text[:1] in ("\t", "\r", "\n") else text
