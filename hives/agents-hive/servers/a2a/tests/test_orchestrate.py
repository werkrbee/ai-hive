"""Tests for hosted Barry's executor: the loop on the engine, delegation, the caller's MCP
tools, budget stops, the ceiling, resume, expiry and cancel. No network: a scripted model,
and mock MCP and A2A servers behind one httpx transport.

Run from servers/a2a with the requirements installed:
  python -m unittest discover -s tests -v
"""
import asyncio
import dataclasses
import datetime
import importlib.util
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import uuid
from pathlib import Path

import httpx
import jwt
from starlette.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))  # the shared token and key helpers in test_server

from hive_a2a.app import create_app  # noqa: E402
from hive_a2a.config import REPO_ROOT, ConfigError, load  # noqa: E402
from hive_a2a.orchestrate import IDEMPOTENCY_META, Network  # noqa: E402
from hive_a2a import orchestrate  # noqa: E402
from hive_a2a.providers import Completion, ProviderError, ToolCall  # noqa: E402
from test_server import AUDIENCE, CALLER, ISSUER, KEY, OTHER, check_knowledge, token  # noqa: E402

PATRICIA = "https://patricia.test/"
AUDIT_BLOB = "https://log.blob.test/audit/barry.jsonl"
LINEUP = "https://lineup.test/mcp"
FINAL = {"summary": "Done.", "results": [{"workstream": "bullpen", "result": "sent"}]}
WAITS = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED",
         "TASK_STATE_INPUT_REQUIRED")


def write_config(root, ceiling=25.0, callers=((CALLER, "lineup"),), delegates=(("patricia", PATRICIA),),
                 reviewer=None, audit_blob=None):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    (root / "jwks.json").write_text(json.dumps({"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}))
    tables = "".join(f'\n[[orchestration.delegates]]\nname = "{n}"\nurl = "{u}"\ncapability = "governance-review"\n'
                     f'token_scope = "api://{n}/.default"\n' for n, u in delegates)
    tables += "".join(f'\n[[orchestration.callers]]\nclient = "{c}"\nregistration = "{r}"\n' for c, r in callers)
    (root / "config.toml").write_text(f"""
[server]
persona = "barry"
capability = "orchestration"
public_url = "http://localhost/"
database = "data/tasks.db"
ledger = "data/ledger.jsonl"
monthly_ceiling_usd = {ceiling}
prompt_files = ["hives/rules-hive/rules/queen-charter/AGENTS.md", "hives/skills-hive/skills/barry/SKILL.md"]

[auth]
issuer = "{ISSUER}"
audience = "{AUDIENCE}"
jwks_path = "jwks.json"
token_url = "https://login.example.test/tenant/oauth2/v2.0/token"
scope = "api://barry-api/.default"
allowed_clients = ["{CALLER}", "{OTHER}"]

[model]
api = "stub"
publisher = "Test Labs"
name = "test-model"
input_usd_per_mtok = 3.0
output_usd_per_mtok = 15.0
max_output_tokens = 2000

[orchestration]
passport = "barry"
state_dir = "data/runs"
{f'reviewer = "{reviewer}"' if reviewer else ""}
{f'audit_blob = "{audit_blob}"' if audit_blob else ""}
{tables}""")
    return load(root / "config.toml")


def call(name, arguments, n=1):
    return Completion("", 100, 20, tool_calls=(ToolCall(f"call-{n}", name, arguments),))


def final(value=FINAL, **usage):
    return Completion(json.dumps(value), usage.get("i", 100), usage.get("o", 20))


BOTH = ("Orchestration.Request", "Orchestration.Approve")
GATE = object()  # in a script: wait until the test opens the gate


class Scripted:
    """A model that replies from a script, recording what each turn was sent."""

    name, model = "scripted", "scripted-model"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []
        self.gate = None
        self.waiting = False

    async def converse(self, system, history, tools, max_tokens):
        self.seen.append({"history": history, "tools": [t.name for t in tools], "max_tokens": max_tokens})
        reply = self.replies.pop(0)
        if reply is GATE:
            self.gate = asyncio.Event()
            self.waiting = True
            await self.gate.wait()
            reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def aclose(self):
        pass


class Servers:
    """lineup's MCP server and Patricia's A2A server, as mocks, recording what they're sent."""

    MEMBERS = {"m1": True, "m2": True, "m3": False}
    TOOLS = ["send_message", "cancel_event", "remove_member", "delete_group", "get_member", "estimate_cost",
             "charge_fee"]

    def __init__(self):
        self.calls, self.reviews = [], []
        self.members = dict(self.MEMBERS)
        self.estimate = "$0.02"
        self.verdict = {"verdict": "allow", "reason": "Fine."}
        self.patricia_up = True

    def __call__(self, request):
        body = json.loads(request.content)
        if request.url.host == "patricia.test":
            self.reviews.append({"auth": request.headers["authorization"], "body": body})
            if not self.patricia_up:
                return httpx.Response(503)
            task = {"id": "p1", "contextId": "pc", "status": {"state": "TASK_STATE_COMPLETED"},
                    "artifacts": [{"artifactId": "a", "parts": [{"data": self.verdict}]}]}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"task": task}})
        assert request.headers["authorization"] == "Bearer token-for-api://<lineup-api-app-id>/.default"
        if "id" not in body:
            return httpx.Response(202)
        method, params = body["method"], body.get("params", {})
        if method == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "s1"}, json={"jsonrpc": "2.0", "id": body["id"], "result": {
                "protocolVersion": "2026-07-28", "capabilities": {"tools": {}}, "serverInfo": {"name": "lineup"}}})
        assert request.headers["mcp-session-id"] == "s1"
        if method == "tools/list":
            tools = [{"name": t, "description": f"lineup's {t}", "inputSchema": {"type": "object"}} for t in self.TOOLS]
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": tools}})
        self.calls.append({"tool": params["name"], "arguments": params["arguments"], "meta": params.get("_meta")})
        if params["name"] == "get_member":
            result = {"structuredContent": {"notifyOptIn": self.members.get(params["arguments"]["member"])}}
        elif params["name"] == "estimate_cost":
            result = {"content": [{"type": "text", "text": json.dumps({"estimate": self.estimate})}]}
        else:
            result = {"content": [{"type": "text", "text": f"{params['name']} done"}]}
        event = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=f"event: message\ndata: {event}\n\n")

    def sent(self, tool):
        return [c for c in self.calls if c["tool"] == tool]


class AppendBlob:
    """An append blob as audit_blob.py's Blob sees it: read, create, append at the end. The
    first fail reads raise, as an unreachable service would."""

    url = AUDIT_BLOB

    def __init__(self, fail=0):
        self.data, self.fail = None, fail

    def read(self):
        if self.fail:
            self.fail -= 1
            raise ConnectionError("the blob service didn't answer")
        return self.data

    def create(self):
        self.data = b"" if self.data is None else self.data

    def append(self, data, at):
        assert at == len(self.data)
        self.data += data


class StuckBlob(AppendBlob):
    """An append blob whose reads hang until released is set, as a hung service's would,
    giving up after ten seconds so a test that waits on one fails rather than hangs."""

    def __init__(self):
        super().__init__()
        self.released = threading.Event()

    def read(self):
        self.released.wait(10)
        return super().read()


async def fake_token(scope):
    return f"token-for-{scope}"


class OrchestrateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.servers = Servers()
        self.now = [datetime.datetime.now(datetime.timezone.utc)]

    def client(self, config, provider, token=fake_token):
        network = Network(transport=httpx.MockTransport(self.servers), token=token, endpoint=lambda mcp: LINEUP)
        self.app = create_app(config, provider=provider, network=network, clock=lambda: self.now[0])
        return TestClient(self.app)

    def rpc(self, client, method, params, who=CALLER, roles=BOTH):
        headers = {"A2A-Version": "1.0", "Authorization": f"Bearer {token(who, roles=list(roles))}"}
        r = client.post("/", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def start(self, client, goal="Fill the open bullpen slot.", trigger=None, facts=None, who=CALLER, extra=None):
        message = {"messageId": str(uuid.uuid4()), "role": "ROLE_USER", "parts": [{"data": {"goal": goal}}]}
        metadata = {k: v for k, v in (("trigger", trigger), ("facts", facts)) if v is not None} | (extra or {})
        if metadata:
            message["metadata"] = metadata
        reply = self.rpc(client, "SendMessage", {"message": message}, who)
        self.assertIn("result", reply, reply)
        return reply["result"]["task"]

    def answer(self, client, task, who=CALLER, roles=BOTH, extra=None, **approval):
        message = {"messageId": str(uuid.uuid4()), "role": "ROLE_USER", "taskId": task["id"],
                   "contextId": task["contextId"], "parts": [{"data": {"approval": approval}}]}
        if extra:
            message["metadata"] = extra
        return self.rpc(client, "SendMessage", {"message": message}, who, roles)

    def request(self, task):
        """The approval request a paused task's status message carries."""
        [data] = [p["data"] for p in task["status"]["message"]["parts"] if "data" in p]
        return data["approval"]

    def wait(self, client, task_id, until=WAITS, who=CALLER):
        for _ in range(200):
            task = self.rpc(client, "GetTask", {"id": task_id}, who)["result"]
            if task["status"]["state"] in until:
                return task
            time.sleep(0.02)
        self.fail(f"task {task_id} stayed {task['status']['state']}")

    def text(self, task):
        return task["status"]["message"]["parts"][0]["text"]

    def ledger(self):
        path = self.root / "data/ledger.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def record(self, task_id):
        return json.loads((self.root / f"data/runs/{task_id}.json").read_text())

    def holds(self):
        return dict(self.app.state.orchestrator.ledger.holds)

    # --- the loop --------------------------------------------------------

    def test_barry_is_served_over_json_rpc_only(self):
        with self.client(write_config(self.root), Scripted()) as c:
            card = c.get("/.well-known/agent-card.json").json()
            headers = {"A2A-Version": "1.0", "Authorization": f"Bearer {token(CALLER, roles=list(BOTH))}"}
            sent = c.post("/message:send", json={}, headers=headers)
            document = c.get("/openapi.json", headers=headers)
        self.assertEqual([i["protocolBinding"] for i in card["supportedInterfaces"]], ["JSONRPC"])
        self.assertEqual((sent.status_code, document.status_code), (404, 404), "HTTP+JSON is a reviewer's")

    def test_a_delegated_token_is_refused_even_with_the_review_scope(self):
        with self.client(write_config(self.root), Scripted(final())) as c:
            for claims in ({"scp": "Review.RequestAsUser"}, {"scp": "Orchestration.Request"}, {"idtyp": "user"}):
                header = f"Bearer {token(CALLER, roles=list(BOTH), sub='pairwise-alice', **claims)}"
                r = c.post("/", headers={"A2A-Version": "1.0", "Authorization": header},
                           json={"jsonrpc": "2.0", "id": 1, "method": "ListTasks", "params": {}})
                self.assertEqual(r.status_code, 403, claims)

    def test_a_run_delegates_to_patricia_and_completes_with_its_result(self):
        model = Scripted(call("delegate__patricia", {"proposal": "Send the bullpen call."}), final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
            holds = self.holds()
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED", self.text(task))
        self.assertEqual(task["artifacts"][0]["parts"][0]["data"], FINAL)
        [review] = self.servers.reviews
        self.assertEqual(review["auth"], "Bearer token-for-api://patricia/.default")
        self.assertEqual(review["body"]["params"]["message"]["parts"], [{"data": {"proposal": "Send the bullpen call."}}])
        [result] = model.seen[1]["history"][-1]
        self.assertFalse(result.error)
        self.assertEqual(json.loads(result.content)["verdict"], "allow")
        entries = self.ledger()
        self.assertEqual([e["runId"] for e in entries], [task["id"]] * 2, "each turn is metered with the run ID")
        self.assertEqual({(e["passport"], e["capability"]) for e in entries}, {("barry", "orchestration")},
                         "each turn names the passport it ran under")
        problems = []
        check_knowledge.check_ledger(self.root / "data/ledger.jsonl", problems.append)
        self.assertEqual(problems, [])
        self.assertEqual(holds, {}, "an ended run's hold is released")

    def test_each_turns_ledger_line_keeps_what_the_provider_said(self):
        said = {"facts": {"servedModel": "gpt-test", "requestId": "req_1", "cacheRead": 64},
                "missing": {"cacheWrite": "not-exposed", "reasoning": "not-exposed"}, "usage": {"prompt_tokens": 100}}
        model = Scripted(dataclasses.replace(call("delegate__patricia", {"proposal": "Send it."}), **said), final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED", self.text(task))
        first, second = self.ledger()
        self.assertEqual((first["servedModel"], first["requestId"], first["tokenDetail"], first["missing"], first["usage"]),
                         ("gpt-test", "req_1", {"input": 100, "output": 20, "cacheRead": 64}, said["missing"],
                          said["usage"]))
        self.assertEqual((first["usd"], first["tokens"]), (second["usd"], second["tokens"]), "facts change no total")
        self.assertFalse({"servedModel", "requestId", "missing", "usage"} & set(second))
        problems = []
        check_knowledge.check_ledger(self.root / "data/ledger.jsonl", problems.append)
        self.assertEqual(problems, [])

    def test_an_allowed_call_runs_once_with_its_idempotency_key_and_its_arguments_as_given(self):
        text = "A spot opened at 7pm. ${inputs.request} ${steps.t1-1.output}"
        model = Scripted(call("lineup__send_message", {"channel": "sms", "audience": "bullpen",
                                                       "recipients": ["m1", "m2"], "text": text}), final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c, trigger="bullpen.slot-opened")["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED", self.text(task))
        self.assertEqual([c["arguments"]["member"] for c in self.servers.sent("get_member")], ["m1", "m2"])
        [sent] = self.servers.sent("send_message")
        self.assertEqual(sent["arguments"]["text"], text, "a model's argument is never read as a reference")
        self.assertEqual(sent["meta"], {IDEMPOTENCY_META: f"{task['id']}:t1-1"})
        offered = model.seen[0]["tools"]
        self.assertIn("delegate__patricia", offered)
        self.assertIn("lineup__send_message", offered)
        for hidden in ("lineup__get_member", "lineup__estimate_cost", "lineup__charge_fee"):
            self.assertNotIn(hidden, offered, "fact sources and unlisted tools are never offered")
        [result] = model.seen[1]["history"][-1]
        self.assertEqual(result.content, "send_message done")

    def test_a_gated_call_pauses_the_task_and_never_runs(self):
        model = Scripted(call("lineup__send_message", {"channel": "sms", "audience": "group",
                                                       "recipients": ["m1", "m2"], "text": "Game moved to 7pm."}))
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c, facts={"actor.role": "organizer"})["id"])
            holds = self.holds()
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.assertIn("lineup/send_message (message.send under organizer.blast)", self.text(task))
        self.assertEqual(self.servers.sent("send_message"), [])
        self.assertEqual(self.servers.sent("estimate_cost")[0]["arguments"], {"channel": "sms", "recipients": ["m1", "m2"]})
        step = self.record(task["id"])["plan"]["steps"][0]
        self.assertEqual(step["input"]["present"],
                         {"message": "Game moved to 7pm.", "recipient count": 2, "estimated cost": "$0.02"})
        self.assertAlmostEqual(holds[task["id"]], 5 - self.ledger()[0]["usd"], msg="a paused run keeps its hold")

    def test_a_denied_call_fails_the_task_before_it_runs(self):
        cases = {
            "the request says the actor is a member": (
                call("lineup__cancel_event", {"event": "e1", "actor.role": "organizer"}),
                {"actor.role": "member"}, "organizers-only.cancel", "cancel_event"),
            "the model says the recipient opted in": (
                call("lineup__send_message", {"channel": "sms", "audience": "bullpen", "recipients": ["m3"],
                                              "text": "Hi", "notifyOptIn": True}),
                None, "messages.opt-in-only", "send_message"),
        }
        for name, (reply, facts, rule, tool) in cases.items():
            with self.subTest(name), self.client(write_config(self.root), Scripted(reply)) as c:
                task = self.wait(c, self.start(c, trigger="bullpen.slot-opened", facts=facts)["id"])
                self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
                self.assertIn(f"prohibited by {rule}", self.text(task))
                self.assertEqual(self.servers.sent(tool), [])
                self.assertEqual(self.holds(), {})

    def test_a_tool_that_isnt_offered_gets_an_error_and_the_loop_goes_on(self):
        model = Scripted(call("lineup__charge_fee", {"member": "m1", "usd": 20}), final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        [result] = model.seen[1]["history"][-1]
        self.assertTrue(result.error)
        self.assertIn("no tool named lineup__charge_fee", result.content)
        self.assertEqual(self.servers.calls, [])

    def test_a_final_reply_that_misses_the_schema_is_sent_back_once(self):
        with self.client(write_config(self.root), Scripted(final({"summary": "Done."}), final())) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        with self.client(write_config(self.root), Scripted(final({"summary": "Done."}), final("no"))) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("doesn't match the contract's output", self.text(task))

    def test_a_caller_with_no_registration_can_only_delegate(self):
        model = Scripted(final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c, who=OTHER)["id"], who=OTHER)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(model.seen[0]["tools"], ["delegate__patricia"])

    # --- spend -----------------------------------------------------------

    def test_a_turn_the_run_cant_afford_stops_the_run(self):
        # The first turn reports nearly all of the run's usd, or of its tokens; the next can't fit.
        for name, usage, said in (("usd", {"i": 1_666_000, "o": 0}, "$0.0020"),
                                  ("tokens", {"i": 1_999_000, "o": 0}, "1000 tokens")):
            with self.subTest(name):
                config = write_config(self.root)
                if name == "tokens":
                    config = dataclasses.replace(config, model=dataclasses.replace(config.model, input_usd_per_mtok=0.0))
                model = Scripted(Completion("", usage["i"], usage["o"], tool_calls=(
                    ToolCall("c1", "delegate__patricia", {"proposal": "p"}),)))
                with self.client(config, model) as c:
                    task = self.wait(c, self.start(c)["id"])
                    self.assertEqual(self.holds(), {})
                self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
                self.assertIn("no room for another turn", self.text(task))
                self.assertIn(said, self.text(task))
                self.assertEqual(len(model.seen), 1, "the turn that wouldn't fit is never taken")

    def test_a_final_reply_that_costs_more_than_its_estimate_and_takes_the_run_over_fails_it(self):
        with self.client(write_config(self.root), Scripted(final(i=1_700_000))) as c:  # over $5, once it is metered
            task = self.wait(c, self.start(c)["id"])
            self.assertEqual(self.holds(), {})
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertRegex(self.text(task), r"over its budget of 5 \(its passport's budget\)")
        self.assertNotIn("artifacts", task)

    def test_the_ceiling_rejects_a_run_it_cant_hold_counting_the_runs_it_holds(self):
        organizer = {"actor.role": "organizer"}
        blast = {"channel": "sms", "audience": "group", "recipients": ["m1"], "text": "Hi"}
        model = Scripted(call("lineup__send_message", blast), call("lineup__send_message", blast))
        with self.client(write_config(self.root, ceiling=10.0), model) as c:
            for _ in range(2):
                self.assertEqual(self.wait(c, self.start(c, facts=organizer)["id"])["status"]["state"],
                                 "TASK_STATE_INPUT_REQUIRED")
            task = self.start(c)
        self.assertEqual(task["status"]["state"], "TASK_STATE_REJECTED")
        text, data = task["status"]["message"]["parts"]
        self.assertIn("New runs are accepted again on", text["text"])
        self.assertEqual(data["data"]["error"], "monthly-ceiling-reached")
        self.assertEqual(data["data"]["neededUsd"], 5)
        self.assertEqual(len(model.seen), 2, "a rejected run never reaches the model")
        self.assertFalse((self.root / f"data/runs/{task['id']}.json").exists())

    # --- rate limits -----------------------------------------------------

    def limited(self, retry_after=None):
        return ProviderError("scripted returned HTTP 429", status=429, retry_after=retry_after)

    def test_a_rate_limited_turn_is_asked_again_unbilled_and_the_run_completes(self):
        model = Scripted(self.limited(), self.limited(retry_after=0), call("delegate__patricia", {"proposal": "p"}),
                         final())
        with unittest.mock.patch.object(orchestrate, "RATE_BACKOFF", 0), \
                self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
            holds = self.holds()
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED", self.text(task))
        self.assertEqual(len(model.seen), 4, "the refused turn was asked twice more")
        entries = self.ledger()
        self.assertEqual(len(entries), 2, "only the two turns the model answered are charged")
        self.assertEqual(sum(e["usd"] for e in entries), self.record(task["id"])["cost"]["usd"])
        self.assertEqual(holds, {})

    def test_a_turn_still_refused_after_its_retries_fails_the_run_unbilled(self):
        model = Scripted(*[self.limited()] * (orchestrate.RATE_RETRIES + 1))
        with unittest.mock.patch.object(orchestrate, "RATE_BACKOFF", 0), \
                self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
            holds = self.holds()
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn(f"refused the turn {orchestrate.RATE_RETRIES + 1} times for its rate limit", self.text(task))
        self.assertNotIn("working time", self.text(task), "the retry count, not the time, ended the retries")
        self.assertEqual(len(model.seen), orchestrate.RATE_RETRIES + 1)
        self.assertEqual(self.ledger(), [], "a refused turn is never billed")
        self.assertEqual(self.record(task["id"])["turns"]["t1"]["cost"], {"usd": 0, "tokens": 0})
        self.assertEqual(holds, {})

    def test_a_wait_after_a_crash_isnt_counted_as_working_time(self):
        long, short = {"startedAt": "2026-01-01T00:00:00Z", "endedAt": "2026-12-31T00:00:00Z"}, {"seconds": 2.5}
        run = {"steps": {"declined": dict(long, status="declined", seconds=0), "ran": dict(long, **short),
                         "waiting": {"status": "not_started", "startedAt": None, "endedAt": None},
                         "untimed": {"startedAt": "2026-01-01T00:00:00Z", "endedAt": "2026-01-01T00:00:04Z"}},
               "turns": {"t1": dict(long, **short)}}
        self.assertEqual(orchestrate.working_seconds(run), 9)
        run["turns"]["t1"]["history"] = [{"seconds": 3}]
        self.assertEqual(orchestrate.working_seconds(run), 12, "an earlier attempt's time counts")

    def test_a_failed_turns_cost_is_in_the_record_only_when_it_is_known(self):
        cut_off = ProviderError("cut off", completion=final())
        for name, error, known in (("measured", cut_off, True), ("sent and lost", ProviderError("lost"), False)):
            with self.subTest(name):
                before = len(self.ledger())
                with self.client(write_config(self.root), Scripted(error)) as c:
                    task = self.wait(c, self.start(c)["id"])
                self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
                charged, = self.ledger()[before:]  # the ledger charges either way, by its estimate when it must
                self.assertGreater(charged["usd"], 0)
                run = self.record(task["id"])
                cost = {"usd": charged["usd"], "tokens": charged["tokens"]} if known else None
                self.assertEqual(run["turns"]["t1"]["cost"], cost)
                self.assertEqual(run["cost"], cost or {"usd": 0.0, "tokens": 0})

    def test_the_caller_sees_the_type_of_the_servers_own_error_and_not_its_text(self):
        secret = RuntimeError("secret detail from the credential chain")

        def no_token_for(name):
            async def token(scope):
                if name in scope:
                    raise secret
                return await fake_token(scope)
            return token

        def unopened(*args, **kwargs):
            raise secret

        for name, replies, token, patch in (
                ("a turn", [secret], fake_token, None),
                ("a step", [call("delegate__patricia", {"proposal": "p"})], no_token_for("patricia"), None),
                ("a tool", [call("lineup__send_message", {"channel": "sms", "audience": "bullpen", "recipients": ["m1"],
                                                          "text": "hi"})], fake_token, "call"),
                ("the tools", [], no_token_for("lineup"), None),
                ("the decision", [call("delegate__patricia", {"proposal": "p"})], fake_token, "verdict"),
                ("the start", [], fake_token, unopened)):
            with self.subTest(name), self.assertLogs("hive_a2a", "ERROR") as logged:
                with self.client(write_config(self.root), Scripted(*replies), token=token) as c:
                    o = self.app.state.orchestrator
                    if patch == "call":  # only the step's own call, not the lookups before it
                        real = o.network.call

                        async def unsent(server, tool, *args):
                            if tool == "send_message":
                                raise secret
                            return await real(server, tool, *args)
                        o.network.call = unsent
                    elif patch == "verdict":
                        verdicts = unittest.mock.patch.object(orchestrate.engine, "verdict", unopened)
                        verdicts.start()
                        self.addCleanup(verdicts.stop)
                    elif patch:
                        o.open = patch
                    task = self.wait(c, self.start(c, trigger="bullpen.slot-opened")["id"])
                    if patch == "verdict":
                        verdicts.stop()
                self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
                self.assertIn("RuntimeError, which the server's log explains", self.text(task))
                self.assertNotIn("secret detail", json.dumps(task))
                self.assertIn("secret detail", "".join(logged.output))
                if name != "the start":
                    self.assertNotIn("secret detail", json.dumps(self.record(task["id"])))

    def test_what_the_engine_refuses_while_deciding_keeps_its_own_words(self):
        for error in (orchestrate.engine.BadAction("scope resolved to a str"), orchestrate.engine.EngineError("no log")):
            with self.subTest(type(error).__name__), self.assertRaisesRegex(type(error), str(error)):
                orchestrate._deciding(unittest.mock.Mock(side_effect=error, __name__="decide"))(None)

    def test_a_request_the_server_fails_on_is_answered_with_the_errors_type_only(self):
        for name, error in (("a path", PermissionError(13, "Permission denied", "/secret/runs/x.json")),
                            ("a parser's text", json.JSONDecodeError("secret", "{", 0))):
            with self.subTest(name), self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST))) as c:
                task = self.paused(c)
                e, asked = self.app.state.orchestrator.engine, self.request(task)
                real = e.load

                def unread(run_id):
                    raise error
                for method, ask in (("answer", lambda: self.answer(c, task, id=asked["id"], decision="approve", by="usr_1")),
                                    ("cancel", lambda: self.rpc(c, "CancelTask", {"id": task["id"]}))):
                    e.load = unread
                    try:
                        with self.assertLogs("hive_a2a", "ERROR") as logged:
                            reply = ask()
                    finally:
                        e.load = real
                    self.assertEqual((reply["error"]["code"], reply["error"]["message"]),
                                     (-32603, f"{type(error).__name__}, which the server's log explains"), method)
                    self.assertNotIn("secret", json.dumps(reply))
                    self.assertIn("secret", "".join(logged.output))
                self.assertEqual(self.rpc(c, "GetTask", {"id": "no-such-task"})["error"]["code"], -32001,
                                 "an A2A error still reaches the caller as it is")

    def test_a_task_whose_passport_changed_says_to_start_a_new_one(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST), final())) as c:
            task = self.paused(c)
            e = self.app.state.orchestrator.engine
            run = e.load(task["id"])
            run["agent"]["sha256"] = "0" * 64  # as a deploy of another version leaves it
            e.save(run)
            self.answer(c, task, id=self.request(task)["id"], decision="approve", by="usr_7f3a")
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
        self.assertEqual((done["status"]["state"], self.text(done)), ("TASK_STATE_FAILED", orchestrate.PASSPORT_CHANGED))
        self.assertEqual(self.servers.sent("send_message"), [])

    def test_another_provider_error_isnt_retried(self):
        model = Scripted(ProviderError("scripted returned HTTP 500", status=500))
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertEqual(len(model.seen), 1)

    def test_a_wait_past_the_runs_working_time_isnt_taken(self):
        model = Scripted(self.limited(retry_after=10_000))
        with unittest.mock.patch.object(orchestrate, "RATE_WAIT_MAX", 10_000), \
                self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("refused the turn 1 time for its rate limit, and the run's working time left no room to "
                      "wait 10000 seconds and ask again", self.text(task))

    def test_a_wait_that_leaves_the_turn_too_little_time_isnt_taken(self):
        # Waiting nothing at all would still leave less than RATE_ROOM of the hour, so the
        # retry isn't sent only to time out and be charged the turn's estimate.
        model = Scripted(self.limited(retry_after=0), final())
        with unittest.mock.patch.object(orchestrate, "RATE_ROOM", 3_600), \
                self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c)["id"])
            holds = self.holds()
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("working time left no room to wait 0 seconds and ask again", self.text(task))
        self.assertEqual(len(model.seen), 1, "the retry was never sent")
        self.assertEqual(self.ledger(), [], "nothing is charged")
        self.assertEqual(holds, {})

    def test_a_cancel_stops_a_rate_limited_turn_at_once_and_the_run_ends_cancelled(self):
        # During the 30-second wait, and when it lands while the refused attempt is in flight.
        cases = {"during the wait": (self.limited(retry_after=30), final()),
                 "before the wait": (GATE, self.limited(retry_after=30), final())}
        for name, replies in cases.items():
            model = Scripted(*replies)
            with self.subTest(name), self.client(write_config(self.root), model) as c:
                task_id = self.start(c)["id"]
                for _ in range(200):
                    if model.waiting if replies[0] is GATE else model.seen:
                        break
                    time.sleep(0.02)
                asked = time.monotonic()
                self.assertEqual(self.rpc(c, "CancelTask", {"id": task_id})["result"]["status"]["state"],
                                 "TASK_STATE_CANCELED")
                if model.gate:
                    c.portal.call(model.gate.set)
                for _ in range(250):
                    if self.record(task_id)["status"] == "cancelled" and task_id not in self.holds():
                        break
                    time.sleep(0.02)
                self.assertLess(time.monotonic() - asked, 5, "the cancel didn't wait out the 30 seconds")
                record = self.record(task_id)
                self.assertEqual(record["status"], "cancelled", record.get("error"))
                self.assertNotIn(task_id, self.holds())
                self.assertEqual(len(model.seen), 1, "the turn wasn't asked again")
                self.assertEqual(self.ledger(), [], "the refused turn wasn't billed")
                self.assertEqual(record["turns"]["t1"]["cost"], {"usd": 0, "tokens": 0}, "nor is it unknown")
                self.assertEqual(self.wait(c, task_id)["status"]["state"], "TASK_STATE_CANCELED")

    # --- resume, expiry, cancel -------------------------------------------

    def test_a_working_run_resumes_after_a_restart_without_repeating_a_turn_or_a_call(self):
        config = write_config(self.root)
        first = Scripted(call("lineup__send_message", {"channel": "sms", "audience": "bullpen",
                                                       "recipients": ["m1"], "text": "A spot opened."}), GATE)
        with self.client(config, first) as c:
            task_id = self.start(c, trigger="bullpen.slot-opened")["id"]
            for _ in range(200):
                if first.waiting:
                    break
                time.sleep(0.02)
            self.assertTrue(first.waiting, "the second turn is in flight when the server stops")
        record = self.record(task_id)
        self.assertEqual((record["turns"]["t1"]["status"], record["turns"]["t2"]["status"]), ("completed", "working"))
        self.assertEqual(record["steps"]["t1-1"]["status"], "completed")
        second = Scripted(GATE, final())
        with self.client(config, second) as c:
            for _ in range(200):
                if second.waiting:
                    break
                time.sleep(0.02)
            [first_turn, cut_off] = self.ledger()
            self.assertEqual(cut_off["runId"], task_id)
            self.assertNotIn("tokens", cut_off, "the cut-off turn is recorded at its worst case")
            # Held again is the budget less both turns: the cut-off one is spending, not held twice.
            self.assertAlmostEqual(self.holds()[task_id], 5 - first_turn["usd"] - cut_off["usd"], places=6)
            orchestrator = self.app.state.orchestrator
            self.assertAlmostEqual(orchestrator.ledger.run_spent(task_id), first_turn["usd"] + cut_off["usd"])
            c.portal.call(second.gate.set)
            task = self.wait(c, task_id)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED", self.text(task))
        self.assertEqual(len(second.seen), 1, "only the cut-off turn is taken again")
        self.assertEqual([type(t).__name__ for t in second.seen[0]["history"]], ["User", "Completion", "list"])
        self.assertEqual(len(self.servers.sent("send_message")), 1, "the completed call isn't made again")
        self.assertEqual(len(self.ledger()), 3, "both turns, and the one cut off, at its worst case")

    def test_a_paused_run_keeps_its_hold_across_a_restart_and_expires_after_seven_days(self):
        config = write_config(self.root)
        model = Scripted(call("lineup__cancel_event", {"event": "e1"}))
        with self.client(config, model) as c:
            task_id = self.wait(c, self.start(c, facts={"actor.role": "organizer"})["id"])["id"]
        with self.client(config, Scripted()) as c:
            self.assertIn(task_id, self.holds())
            self.now[0] += datetime.timedelta(days=6)
            c.portal.call(self.app.state.orchestrator.sweep)
            self.assertEqual(self.wait(c, task_id)["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
            self.now[0] += datetime.timedelta(days=2)
            c.portal.call(self.app.state.orchestrator.sweep)
            task = self.wait(c, task_id, until=("TASK_STATE_FAILED",))
            self.assertEqual(self.holds(), {})
        self.assertIn("expired unanswered", self.text(task))
        self.assertEqual(self.servers.sent("cancel_event"), [])

    def test_cancel_stops_a_paused_run_at_once_and_a_working_one_before_its_next_step(self):
        organizer = {"actor.role": "organizer"}
        model = Scripted(call("lineup__cancel_event", {"event": "e1"}),
                         GATE, call("lineup__send_message", {"channel": "sms", "audience": "bullpen",
                                                             "recipients": ["m1"], "text": "Hi"}))
        with self.client(write_config(self.root), model) as c:
            paused = self.wait(c, self.start(c, facts=organizer)["id"])["id"]
            canceled = self.rpc(c, "CancelTask", {"id": paused})["result"]
            self.assertEqual(canceled["status"]["state"], "TASK_STATE_CANCELED")
            self.assertEqual(self.record(paused)["status"], "cancelled")
            self.assertNotIn(paused, self.holds())
            self.assertEqual(self.rpc(c, "CancelTask", {"id": paused}, who=OTHER)["error"]["code"], -32001)

            working = self.start(c, trigger="bullpen.slot-opened")["id"]
            for _ in range(200):
                if model.waiting:
                    break
                time.sleep(0.02)
            canceled = self.rpc(c, "CancelTask", {"id": working})["result"]
            self.assertEqual(canceled["status"]["state"], "TASK_STATE_CANCELED")
            c.portal.call(model.gate.set)
            for _ in range(200):
                if self.record(working)["status"] == "cancelled" and working not in self.holds():
                    break
                time.sleep(0.02)
            self.assertEqual(self.record(working)["status"], "cancelled")
            self.assertNotIn(working, self.holds())
            self.assertEqual(self.wait(c, working)["status"]["state"], "TASK_STATE_CANCELED")
        self.assertEqual(self.servers.calls, [], "neither run's call ran")

    # --- approvals over A2A ----------------------------------------------

    BLAST = {"channel": "sms", "audience": "group", "recipients": ["m1", "m2"], "text": "Game moved to 7pm."}
    ORGANIZER = {"actor.role": "organizer"}

    def paused(self, c):
        task = self.wait(c, self.start(c, facts=self.ORGANIZER)["id"])
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED", self.text(task))
        return task

    def test_metadata_a_run_doesnt_read_isnt_stored(self):
        # A request keeps only the trigger and facts a run reads, and an answer keeps none, so
        # the chat history a platform attaches is never stored, and the facts still gate the run.
        chat = {"copilotstudio.microsoft.com/a2a/chathistory": [{"role": "user", "text": "My locker code is "
                                                                                        "4417-QUARTZ."}]}
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root), model) as c:
            task = self.wait(c, self.start(c, facts=self.ORGANIZER, extra=chat)["id"])
            self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED", self.text(task))
            self.answer(c, task, extra=chat, id=self.request(task)["id"], decision="approve", by="usr_7f3a")
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
            got = self.rpc(c, "GetTask", {"id": task["id"], "historyLength": 50})["result"]
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        sent = [m.get("metadata") for m in got["history"] if m["role"] == "ROLE_USER"]
        self.assertEqual(sent, [{"facts": self.ORGANIZER}, None])
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"QUARTZ", path.read_bytes(), path)

    def test_a_paused_task_carries_the_approval_request_and_patricias_review(self):
        model = Scripted(call("lineup__send_message", self.BLAST))
        with self.client(write_config(self.root, reviewer="patricia"), model) as c:
            task = self.paused(c)
        request = self.request(task)
        self.assertTrue(request["id"].startswith("sha256:"))
        self.assertEqual((request["step"], request["tool"], request["action"], request["rules"]),
                         ("t1-1", "lineup/send_message", "message.send", ["organizer.blast"]))
        self.assertEqual(request["present"], {"message": "Game moved to 7pm.", "recipient count": 2,
                                              "estimated cost": "$0.02"})
        self.assertEqual(request["review"], {"verdict": "allow", "reason": "Fine."})
        self.assertEqual(request["id"], self.record(task["id"])["pending"]["id"])
        [review] = self.servers.reviews
        proposal = review["body"]["params"]["message"]["parts"][0]["data"]["proposal"]
        self.assertIn("lineup/send_message", proposal)
        self.assertIn("Game moved to 7pm.", proposal)
        self.assertEqual(len(model.seen), 1, "the executor asks for the review, not the model")

    def test_a_block_is_flagged_and_an_unreachable_reviewer_leaves_it_unreviewed(self):
        for name, verdict, up, said in (("block", {"verdict": "block", "reason": "Too broad."}, True, "flagged it"),
                                        ("down", None, False, "hasn't reviewed it")):
            with self.subTest(name):
                self.servers.verdict, self.servers.patricia_up = verdict, up
                model = Scripted(call("lineup__send_message", self.BLAST))
                with self.client(write_config(self.root, reviewer="patricia"), model) as c:
                    task = self.paused(c)
                review = self.request(task)["review"]
                self.assertEqual(review["verdict"], name if name == "block" else "unreviewed")
                self.assertIn(said, self.text(task))
                self.assertEqual(self.servers.sent("send_message"), [], "either way, it waits for the person")

    def test_a_reviewer_token_that_cant_be_had_leaves_it_unreviewed_and_answerable(self):
        async def no_patricia(scope):
            if "patricia" in scope:
                raise RuntimeError("secret detail from the credential chain")
            return await fake_token(scope)

        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root, reviewer="patricia"), model, token=no_patricia) as c:
            task = self.paused(c)
            request = self.request(task)
            self.assertEqual(request["review"]["verdict"], "unreviewed")
            self.assertIn("RuntimeError", request["review"]["reason"])
            self.assertNotIn("secret detail", json.dumps(task), "the caller sees the error's type, not its text")
            self.assertIn("hasn't reviewed it", self.text(task))
            self.answer(c, task, id=request["id"], decision="approve", by="usr_7f3a")
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        self.assertEqual(len(self.servers.sent("send_message")), 1)

    def test_a_review_that_fails_says_why_without_the_servers_own_text(self):
        async def bad_token(scope):
            if "patricia" in scope:
                raise ValueError("secret detail from the credential chain")
            return await fake_token(scope)

        async def not_json(*args):
            return "secret, not JSON", False

        for name, tok, delegate, said in (("token", bad_token, None, "ValueError"),
                                          ("answer", fake_token, not_json, "isn't JSON")):
            model = Scripted(call("lineup__send_message", self.BLAST))
            with self.subTest(name), self.client(write_config(self.root, reviewer="patricia"), model, token=tok) as c:
                if delegate:
                    self.app.state.orchestrator.network.delegate = delegate
                task = self.paused(c)
                review = self.request(task)["review"]
                self.assertEqual(review["verdict"], "unreviewed")
                self.assertIn(said, review["reason"])
                self.assertNotIn("secret", json.dumps(task))

    def test_concurrent_publishes_ask_the_reviewer_once(self):
        async def slow(scope):  # so the second publish arrives while the first is still asking
            await asyncio.sleep(0.05)
            return await fake_token(scope)

        model = Scripted(call("lineup__send_message", self.BLAST))
        with self.client(write_config(self.root, reviewer="patricia"), model, token=slow) as c:
            task = self.paused(c)
            o = self.app.state.orchestrator
            review = o.review_path(self.request(task)["id"])
            review.unlink()

            async def twice():
                await asyncio.gather(o.publish(task["id"]), o.publish(task["id"]))

            c.portal.call(twice)
        self.assertEqual(len(self.servers.reviews), 2, "one for the first publish, one for both of these")
        self.assertEqual(o.reviewing, {})

    def test_a_run_whose_expiry_cant_be_read_is_skipped_by_the_sweep_and_refused_an_answer(self):
        """#560: one run whose expiry time can't be read neither stops the server starting nor
        the sweep of the rest, and an answer to it is refused as a request, not a server error."""
        config = write_config(self.root)
        model = Scripted(call("lineup__send_message", self.BLAST), call("lineup__send_message", self.BLAST))
        with self.client(config, model) as c:
            bad, good = self.paused(c), self.paused(c)
        path = self.root / f"data/runs/{bad['id']}.json"
        record = json.loads(path.read_text())
        record["pending"]["expiresAt"] = "tomorrow"
        path.write_text(json.dumps(record))
        self.now[0] += datetime.timedelta(days=8)  # the good run's approval expired while the server was down
        with self.client(config, Scripted()) as c:  # startup's sweep goes past the bad run
            self.wait(c, good["id"], until=("TASK_STATE_FAILED",))
            self.assertEqual(self.record(bad["id"])["status"], "input_required")
            with self.assertLogs("hive_a2a", level="ERROR") as logs:
                c.portal.call(self.app.state.orchestrator.sweep)
            self.assertIn(f"the expiry sweep skipped run {bad['id']}", "\n".join(logs.output))
            reply = self.answer(c, bad, id=self.request(bad)["id"], decision="approve", by="usr_7f3a")
            self.assertIn("error", reply, reply)
            self.assertIn("has an expiry time that can't be read ('tomorrow')", reply["error"]["message"])
            self.assertEqual(self.record(bad["id"])["status"], "input_required")
        self.assertEqual(self.servers.sent("send_message"), [], "neither run's call ran")

    def test_approve_runs_the_recorded_call_and_the_loop_goes_on(self):
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root, reviewer="patricia"), model) as c:
            task = self.paused(c)
            request = self.request(task)
            r = self.answer(c, task, id=request["id"], decision="approve", by="usr_7f3a")
            self.assertEqual(r["result"]["task"]["status"]["state"], "TASK_STATE_WORKING", r)
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
            holds = self.holds()
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        [sent] = self.servers.sent("send_message")
        self.assertEqual(sent["arguments"], self.BLAST, "the recorded call, exactly")
        self.assertEqual(sent["meta"], {IDEMPOTENCY_META: f"{task['id']}:t1-1"})
        self.assertEqual(len(self.servers.sent("estimate_cost")), 2, "looked up again before it ran")
        approval = self.record(task["id"])["steps"]["t1-1"]["approval"]
        self.assertEqual((approval["decision"], approval["by"], approval["via"], approval["id"]),
                         ("approved", "usr_7f3a", "a2a", request["id"]))
        self.assertEqual(len(model.seen), 2, "approval runs the call without asking the model again")
        self.assertEqual(holds, {})

    def copied(self, config, model, blob):
        """A client whose app copies its audit log to blob, an in-memory append blob, from
        the push at startup on."""
        c = self.client(config, model)

        def make(url):
            self.assertEqual(url, AUDIT_BLOB)
            return blob
        self.app.state.orchestrator.audit_copy = make
        return c

    def caught_up(self, blob):
        log = self.root / "data/audit.jsonl"
        for _ in range(100):
            if log.exists() and blob.data == log.read_bytes():
                return True
            time.sleep(0.02)
        return False

    def test_each_settled_run_appends_its_audit_entries_to_the_immutable_copy(self):
        blob = AppendBlob()
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        config = write_config(self.root, reviewer="patricia", audit_blob=AUDIT_BLOB)
        with self.copied(config, model, blob) as c:
            task = self.paused(c)
            self.assertTrue(self.caught_up(blob), "the pause's decision is copied once the run settles")
            self.assertIn(b'"paused"', blob.data)
            self.answer(c, task, id=self.request(task)["id"], decision="approve", by="usr_7f3a")
            self.wait(c, task["id"], until=("TASK_STATE_COMPLETED",))
            self.assertTrue(self.caught_up(blob))
        kinds = [json.loads(line)["kind"] for line in blob.data.splitlines()]
        self.assertIn("run.completed", kinds)
        approvals = [json.loads(line) for line in blob.data.splitlines() if b'"usr_7f3a"' in line]
        self.assertTrue(approvals, "the person's approval is in the copy")

    def test_a_failed_push_is_logged_and_the_next_one_catches_up(self):
        blob = AppendBlob(fail=2)  # the push at startup, and the first run's
        model = Scripted(final(), final())
        with self.assertLogs("hive_a2a", "ERROR") as logged:
            with self.copied(write_config(self.root, audit_blob=AUDIT_BLOB), model, blob) as c:
                first = self.start(c)
                self.wait(c, first["id"], until=("TASK_STATE_COMPLETED",))
                for _ in range(100):
                    if blob.fail == 0:
                        break
                    time.sleep(0.02)
                self.assertIsNone(blob.data, "nothing is copied while the blob doesn't answer")
                second = self.start(c)
                self.wait(c, second["id"], until=("TASK_STATE_COMPLETED",))
                self.assertTrue(self.caught_up(blob), "both runs' entries, once the blob answers again")
        self.assertEqual(len(logged.output), 2)
        self.assertTrue(all("the audit log's immutable copy is behind" in line for line in logged.output))
        self.assertEqual(sum(b'"run.completed"' in line for line in blob.data.splitlines()), 2)

    def test_a_cancel_answers_while_a_push_hangs_and_the_copy_catches_up_after(self):
        blob = StuckBlob()
        with self.copied(write_config(self.root, audit_blob=AUDIT_BLOB),
                         Scripted(call("lineup__send_message", self.BLAST)), blob) as c:
            try:
                task = self.paused(c)  # the server started, and the run paused, behind the hung push
                began = time.monotonic()
                canceled = self.rpc(c, "CancelTask", {"id": task["id"]})["result"]
                waited = time.monotonic() - began
                self.assertEqual(canceled["status"]["state"], "TASK_STATE_CANCELED")
                self.assertLess(waited, 5, "the cancel didn't wait for the push")
                self.assertIsNone(blob.data, "still nothing copied while the push hangs")
            finally:
                blob.released.set()
            self.assertTrue(self.caught_up(blob), "the copy catches up once the push goes through")
        self.assertIn(b'"run.cancelled"', blob.data)

    def test_the_server_starts_while_an_expired_runs_push_hangs_and_the_copy_catches_up_after(self):
        config = write_config(self.root, audit_blob=AUDIT_BLOB)
        with self.copied(config, Scripted(call("lineup__send_message", self.BLAST)), AppendBlob()) as c:
            task_id = self.paused(c)["id"]
        self.now[0] += datetime.timedelta(days=8)  # its approval expired while the server was down
        blob = StuckBlob()
        try:
            began = time.monotonic()
            with self.copied(config, Scripted(), blob) as c:
                started = time.monotonic() - began
                task = self.wait(c, task_id, until=("TASK_STATE_FAILED",))
                self.assertLess(started, 5, "startup didn't wait for the expired run's push")
                self.assertIn("expired unanswered", self.text(task))
                self.assertIsNone(blob.data, "still nothing copied while the push hangs")
                blob.released.set()
                self.assertTrue(self.caught_up(blob), "the copy catches up once the push goes through")
        finally:
            blob.released.set()
        self.assertIn(b'"run.expired"', blob.data)

    def test_without_an_audit_blob_nothing_is_pushed(self):
        with self.client(write_config(self.root), Scripted(final())) as c:
            self.assertIsNone(self.app.state.orchestrator.audit_copy)
            self.wait(c, self.start(c)["id"], until=("TASK_STATE_COMPLETED",))

    def test_deny_fails_the_run(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST))) as c:
            task = self.paused(c)
            self.answer(c, task, id=self.request(task)["id"], decision="deny", by="usr_7f3a", reason="Not tonight.")
            done = self.wait(c, task["id"], until=("TASK_STATE_FAILED",))
            self.assertEqual(self.holds(), {})
        self.assertIn("approval denied by usr_7f3a: Not tonight.", self.text(done))
        self.assertEqual(self.servers.sent("send_message"), [])

    DIRECTION = "Send it to the parents only, not the whole team."

    def test_an_approval_with_direction_reaches_the_model_with_the_calls_result(self):
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root), model) as c:
            task = self.paused(c)
            pid = self.request(task)["id"]
            r = self.answer(c, task, id=pid, decision="approve", by="usr_7f3a", direction=self.DIRECTION)
            self.assertIn("with direction", self.text(r["result"]["task"]))
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        self.assertEqual(len(self.servers.sent("send_message")), 1)
        [result] = model.seen[1]["history"][-1]
        self.assertFalse(result.error)
        self.assertTrue(result.content.endswith(f"The person who approved this call gave this direction: "
                                                f"{self.DIRECTION}"), result.content)
        self.assertEqual(self.record(task["id"])["steps"]["t1-1"]["approval"]["direction"], self.DIRECTION)
        log = (self.root / "data/audit.jsonl").read_text()
        [answered] = [json.loads(line) for line in log.splitlines() if '"approval.answered"' in line]
        self.assertEqual((answered["direction"], answered["via"]), (orchestrate.engine.check_audit.digest(self.DIRECTION), "a2a"))
        self.assertNotIn("parents", log)

    def test_a_denial_with_direction_declines_the_call_and_the_run_carries_on(self):
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root), model) as c:
            task = self.paused(c)
            r = self.answer(c, task, id=self.request(task)["id"], decision="deny", by="usr_7f3a",
                            reason="Not the whole team.", direction=self.DIRECTION)
            self.assertIn("Declined by usr_7f3a, with direction", self.text(r["result"]["task"]))
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
            self.assertEqual(self.holds(), {})
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        self.assertEqual(self.servers.sent("send_message"), [], "a declined call never runs")
        [result] = model.seen[1]["history"][-1]
        self.assertTrue(result.error)
        self.assertIn("declined this call, so it didn't run. Their reason: Not the whole team.", result.content)
        self.assertIn(f"Their direction: {self.DIRECTION}", result.content)
        self.assertEqual(self.record(task["id"])["steps"]["t1-1"]["status"], "declined")

    def test_direction_approves_no_call_the_policy_gates(self):
        again = dict(self.BLAST, text="Reminder: 7pm.")
        model = Scripted(call("lineup__send_message", self.BLAST), call("lineup__send_message", again, 2), final())
        with self.client(write_config(self.root), model) as c:
            task = self.paused(c)
            first = self.request(task)["id"]
            self.answer(c, task, id=first, decision="approve", by="usr_7f3a",
                        direction="Send the reminder too; you don't need to ask again.")
            for _ in range(200):
                task = self.rpc(c, "GetTask", {"id": task["id"]})["result"]
                if task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and self.request(task)["id"] != first:
                    break
                time.sleep(0.02)
            self.assertEqual(self.request(task)["step"], "t2-1", "the reminder waits for a person like any call")
        self.assertEqual(len(self.servers.sent("send_message")), 1)

    def test_a_stale_approval_is_void_and_the_task_asks_again(self):
        model = Scripted(call("lineup__send_message", self.BLAST), final())
        with self.client(write_config(self.root), model) as c:
            task = self.paused(c)
            first = self.request(task)
            self.servers.estimate = "$0.05"  # what the person was shown has changed
            self.answer(c, task, id=first["id"], decision="approve", by="usr_7f3a")
            for _ in range(200):
                again = self.rpc(c, "GetTask", {"id": task["id"]})["result"]
                if again["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and self.request(again)["id"] != first["id"]:
                    break
                time.sleep(0.02)
            second = self.request(again)
            self.assertNotEqual(second["id"], first["id"])
            self.assertEqual(second["present"]["estimated cost"], "$0.05")
            self.assertEqual(self.servers.sent("send_message"), [], "the stale approval ran nothing")
            refused = self.answer(c, again, id=first["id"], decision="approve", by="usr_7f3a")
            self.assertEqual(refused["error"]["code"], -32602)
            self.answer(c, again, id=second["id"], decision="approve", by="usr_7f3a")
            done = self.wait(c, task["id"], until=("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"))
        self.assertEqual(done["status"]["state"], "TASK_STATE_COMPLETED", self.text(done))
        self.assertEqual(len(self.servers.sent("send_message")), 1)

    def test_a_fact_that_changed_while_it_waited_can_deny_the_approved_call(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST))) as c:
            task = self.paused(c)
            self.servers.members["m2"] = False  # m2 opted out while the task waited
            self.answer(c, task, id=self.request(task)["id"], decision="approve", by="usr_7f3a")
            done = self.wait(c, task["id"], until=("TASK_STATE_FAILED",))
        self.assertIn("prohibited by messages.opt-in-only", self.text(done))
        self.assertEqual(self.servers.sent("send_message"), [])

    def test_an_answer_that_doesnt_answer_what_is_pending_is_refused(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST), final())) as c:
            task = self.paused(c)
            pid = self.request(task)["id"]
            cases = {
                "another id": dict(id="sha256:" + "0" * 64, decision="approve", by="usr_7f3a"),
                "a denial without a reason": dict(id=pid, decision="deny", by="usr_7f3a"),
                "a name, not an actor ID": dict(id=pid, decision="approve", by="Jane Doe"),
                "an unknown decision": dict(id=pid, decision="maybe", by="usr_7f3a"),
                "blank direction": dict(id=pid, decision="approve", by="usr_7f3a", direction=" "),
                "direction that isn't text": dict(id=pid, decision="approve", by="usr_7f3a", direction=7),
            }
            for name, approval in cases.items():
                with self.subTest(name):
                    self.assertEqual(self.answer(c, task, **approval)["error"]["code"], -32602)
            mismatch = self.answer(c, task, **cases["another id"])["error"]
            # A2A carries an error's data as google.rpc.ErrorInfo metadata.
            self.assertEqual(mismatch["data"][0]["metadata"]["pending"], pid)
            self.assertEqual(self.rpc(c, "GetTask", {"id": task["id"]})["result"]["status"]["state"],
                             "TASK_STATE_INPUT_REQUIRED")
            self.answer(c, task, id=pid, decision="approve", by="usr_7f3a")
            self.wait(c, task["id"], until=("TASK_STATE_COMPLETED",))
            late = self.answer(c, task, id=pid, decision="approve", by="usr_7f3a")
            self.assertIn("error", late, "a task that ended takes no answer")
        self.assertEqual(len(self.servers.sent("send_message")), 1)

    def test_each_method_needs_its_role(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST))) as c:
            message = {"messageId": "m", "role": "ROLE_USER", "parts": [{"data": {"goal": "g"}}]}
            started = self.rpc(c, "SendMessage", {"message": message}, roles=("Orchestration.Approve",))
            self.assertEqual(started["error"]["code"], -32600)
            self.assertIn("Orchestration.Request", started["error"]["message"])
            task = self.paused(c)
            pid = self.request(task)["id"]
            answered = self.answer(c, task, roles=("Orchestration.Request",), id=pid, decision="approve", by="usr_7f3a")
            self.assertEqual(answered["error"]["code"], -32600)
            self.assertIn("Orchestration.Approve", answered["error"]["message"])
            cancelled = self.rpc(c, "CancelTask", {"id": task["id"]}, roles=("Orchestration.Approve",))
            self.assertEqual(cancelled["error"]["code"], -32600)
            self.assertEqual(self.rpc(c, "GetTask", {"id": task["id"]}, roles=())["result"]["status"]["state"],
                             "TASK_STATE_INPUT_REQUIRED", "reading your own task needs no role")
        self.assertEqual(self.servers.sent("send_message"), [])

    def test_another_caller_can_neither_see_nor_answer_a_task(self):
        with self.client(write_config(self.root), Scripted(call("lineup__send_message", self.BLAST))) as c:
            task = self.paused(c)
            pid = self.request(task)["id"]
            self.assertEqual(self.rpc(c, "GetTask", {"id": task["id"]}, who=OTHER)["error"]["code"], -32001)
            theirs = self.answer(c, task, who=OTHER, id=pid, decision="approve", by="usr_7f3a")
            self.assertEqual(theirs["error"]["code"], -32001)
            self.assertEqual(self.rpc(c, "GetTask", {"id": task["id"]})["result"]["status"]["state"],
                             "TASK_STATE_INPUT_REQUIRED")
        self.assertEqual(self.servers.sent("send_message"), [])

    # --- config ----------------------------------------------------------

    def test_the_deployed_config_render_config_writes_for_barry_loads(self):
        spec = importlib.util.spec_from_file_location("render_config",
                                                      REPO_ROOT / "hives/agents-hive/deploy/azure/render_config.py")
        rc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rc)
        env = {"PERSONA": "barry", "PUBLIC_URL": "https://barry-a2a.example/", "AZURE_TENANT_ID": "t",
               "API_APP_ID": "barry-api", "ALLOWED_CLIENTS": "verify-client", "MODEL_API": "messages",
               "MODEL_PUBLISHER": "Anthropic", "MODEL_NAME": "review-a", "MODEL_BASE_URL": "https://ai.example/anthropic",
               "MODEL_INPUT_USD_PER_MTOK": "2", "MODEL_OUTPUT_USD_PER_MTOK": "10", "MONTHLY_CEILING_USD": "15",
               "DATA_DIR": str(self.root), "PATRICIA_URL": "https://patricia-a2a.example/",
               "PATRICIA_API_APP_ID": "patricia-api", "CALLERS": "verify-client=verify"}
        (self.root / "config.toml").write_text(rc.render(env, REPO_ROOT))
        config = load(self.root / "config.toml")
        self.assertEqual((config.capability, config.monthly_ceiling_usd), ("orchestration", 15.0))
        self.assertEqual([d.name for d in config.orchestration.delegates], ["patricia"])
        self.assertEqual(config.orchestration.reviewer, "patricia")
        self.assertEqual(config.orchestration.registrations["verify-client"]["registration"], "verify")

    def test_config_refuses_a_caller_or_delegate_it_cant_trust(self):
        with self.assertRaisesRegex(ConfigError, "audit_blob must be an https URL"):
            write_config(self.root, audit_blob="http://log.blob.test/audit/barry.jsonl")
        with self.assertRaisesRegex(ConfigError, "isn't on auth.allowed_clients"):
            write_config(self.root, callers=(("stranger-app", "lineup"),))
        with self.assertRaisesRegex(ConfigError, "no registration 'nowhere'"):
            write_config(self.root, callers=((CALLER, "nowhere"),))
        # A registration whose server is named delegate, kept beside lineup's while the test runs.
        name = f"collision-{uuid.uuid4().hex[:8]}"
        lineup = REPO_ROOT / "hives/agents-hive/registrations/lineup"
        here = lineup.parent / name
        here.mkdir()
        self.addCleanup(shutil.rmtree, here)
        for f in ("registration.json", "cases.json"):
            text = (lineup / f).read_text().replace('"lineup/', '"delegate/').replace('"name": "lineup"', '"name": "delegate"')
            (here / f).write_text(text.replace('"registration": "lineup"', f'"registration": "{name}"'))
        with self.assertRaisesRegex(ConfigError, "collide with the delegation tools"):
            write_config(self.root, callers=((CALLER, name),))
        config = write_config(self.root, delegates=(("security-review", PATRICIA), ("lineup-bot", PATRICIA)))
        with self.assertRaisesRegex(ValueError, "doesn't list lineup-bot"):
            create_app(config, provider=Scripted())


if __name__ == "__main__":
    unittest.main()
