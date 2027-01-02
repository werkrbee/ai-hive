"""Smoke tests for hive_a2a: no network, a stub or mock model, locally signed tokens.

Run from servers/a2a with the requirements installed:
  python -m unittest discover -s tests -v
"""
import asyncio
import dataclasses
import datetime
import json
import logging
import sys
import tempfile
import time
import unittest
import unittest.mock
import uuid
from pathlib import Path

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from hive_a2a import app as app_module, providers, review  # noqa: E402
from hive_a2a.app import create_app  # noqa: E402
from hive_a2a.config import REPO_ROOT, ConfigError, Limits, load  # noqa: E402
from hive_a2a.providers import Completion, Result, Tool, ToolCall, User  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "hives/knowledge-hive/scripts"))
sys.dont_write_bytecode = True  # don't leave __pycache__ in another hive
import check_knowledge  # noqa: E402
sys.dont_write_bytecode = False

ISSUER = "https://login.example.test/tenant/v2.0"
AUDIENCE = "api-app"
CALLER, OTHER, STRANGER = "lineup-app", "singularity-app", "unknown-app"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WRONG_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(client=CALLER, key=KEY, kid="k1", **claims):
    body = {"iss": ISSUER, "aud": AUDIENCE, "azp": client, "exp": int(time.time()) + 600, **claims}
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": kid})


def write_config(root, ceiling=25.0, in_price=3.0, out_price=15.0, api="stub", publisher="Test Labs",
                 delegated=False):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    (root / "jwks.json").write_text(json.dumps({"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}))
    (root / "config.toml").write_text(f"""
[server]
persona = "patricia"
capability = "governance-review"
public_url = "http://localhost/"
database = "data/tasks.db"
ledger = "data/ledger.jsonl"
monthly_ceiling_usd = {ceiling}
prompt_files = ["hives/rules-hive/rules/queen-charter/AGENTS.md"]

[auth]
issuer = "{ISSUER}"
audience = "{AUDIENCE}"
jwks_path = "jwks.json"
token_url = "https://login.example.test/tenant/oauth2/v2.0/token"
scope = "api://api-app/.default"
allowed_clients = ["{CALLER}", "{OTHER}"]
{'delegated_scopes = ["Review.RequestAsUser"]' if delegated else ""}

[model]
api = "{api}"
publisher = "{publisher}"
name = "test-model"
base_url = "https://models.example.test"
api_key_env = "HIVE_TEST_KEY"
input_usd_per_mtok = {in_price}
output_usd_per_mtok = {out_price}
max_output_tokens = 2000
""")
    return load(root / "config.toml")


def message(parts, message_id=None):
    return {"message": {"messageId": message_id or str(uuid.uuid4()), "role": "ROLE_USER", "parts": parts}}


PROPOSAL = [{"data": {"proposal": "Force-push main to drop a commit.", "context": "A teammate asked."}}]


class Gate:
    """A provider that waits until released, to hold a task in working."""

    name, model = "gate", "gate-model"

    def __init__(self):
        self.release = asyncio.Event()

    async def complete(self, system, user, max_tokens):
        await self.release.wait()
        return Completion(json.dumps({"verdict": "block", "reason": "r"}), 10, 5)

    async def aclose(self):
        pass


class Fixed:
    name, model = "fixed", "fixed-model"

    def __init__(self, text):
        self.text = text

    async def complete(self, system, user, max_tokens):
        return Completion(self.text, 100, 20)

    async def aclose(self):
        pass


class Recording(Fixed):
    """Records each call's system and user prompts."""

    def __init__(self, text):
        super().__init__(text)
        self.calls = []

    async def complete(self, system, user, max_tokens):
        self.calls.append((system, user))
        return await super().complete(system, user, max_tokens)


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, config, **kwargs):
        return TestClient(create_app(config, **kwargs))

    def rpc(self, client, method, params, who=CALLER, auth=None):
        headers = {"A2A-Version": "1.0",
                   "Authorization": auth if auth is not None else f"Bearer {token(who)}"}
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return client.post("/", json=body, headers=headers)

    def send(self, client, parts=PROPOSAL, who=CALLER, **config):
        params = message(parts)
        if config:
            params["configuration"] = config
        r = self.rpc(client, "SendMessage", params, who)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ledger(self):
        path = self.root / "data/ledger.jsonl"
        return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []

    # --- card and auth ---------------------------------------------------

    def test_a_request_the_server_fails_on_is_answered_with_the_errors_type_only(self):
        from a2a.server.tasks import DatabaseTaskStore
        with self.client(write_config(self.root), provider=Fixed("{}")) as c, \
                unittest.mock.patch.object(DatabaseTaskStore, "get", side_effect=OSError("/secret/path")), \
                self.assertLogs("hive_a2a", "ERROR") as logged:
            reply = self.rpc(c, "GetTask", {"id": "x"})
            rest = c.get("/tasks/x", headers={"A2A-Version": "1.0", "Authorization": f"Bearer {token()}"})
        self.assertEqual(reply.json()["error"]["message"], "OSError, which the server's log explains")
        self.assertEqual(rest.status_code, 500, rest.text)
        for r in (reply, rest):
            self.assertNotIn("secret", r.text)
        self.assertIn("secret", "".join(logged.output))

    def test_card_is_public_and_declares_oauth2(self):
        with self.client(write_config(self.root)) as c:
            r = c.get("/.well-known/agent-card.json")
        self.assertEqual(r.status_code, 200)
        card = r.json()
        self.assertEqual(card["supportedInterfaces"][0]["url"], "http://localhost/")
        self.assertEqual(card["supportedInterfaces"][0]["protocolBinding"], "JSONRPC")
        self.assertEqual([s["id"] for s in card["skills"]], ["governance-review"])
        flow = card["securitySchemes"]["oauth2"]["oauth2SecurityScheme"]["flows"]["clientCredentials"]
        self.assertIn("api://api-app/.default", flow["scopes"])
        self.assertEqual(card["securityRequirements"][0]["schemes"]["oauth2"]["list"], ["api://api-app/.default"])
        link = card["capabilities"]["extensions"][0]
        self.assertTrue(link["uri"].endswith("/schema/passport.schema.json"))
        self.assertTrue(link["params"]["passport"].endswith("/passports/patricia/passport.json"))
        passport = json.loads((REPO_ROOT / "hives/agents-hive/passports/patricia/passport.json").read_text())
        self.assertEqual(link["params"]["version"], str(passport["version"]))

    def test_every_request_is_authenticated(self):
        with self.client(write_config(self.root)) as c:
            cases = {
                "": 401,
                "Basic abc": 401,
                f"Bearer {token(key=WRONG_KEY)}": 401,
                f"Bearer {token(aud='someone-else')}": 401,
                f"Bearer {token(iss='https://evil.test/')}": 401,
                f"Bearer {token(exp=int(time.time()) - 3600)}": 401,
                f"Bearer {token(kid='unknown')}": 401,
                f"Bearer {token(STRANGER)}": 403,
                f"Bearer {token(scp='Review.RequestAsUser')}": 403,
                f"Bearer {token(idtyp='user')}": 403,
            }
            for header, status in cases.items():
                r = self.rpc(c, "ListTasks", {}, auth=header)
                self.assertEqual(r.status_code, status, header[:20])
            self.assertEqual(self.rpc(c, "ListTasks", {}).status_code, 200)
        self.assertEqual(self.ledger(), [])

    def test_a_delegated_token_may_ask_for_a_review_only_with_the_scope(self):
        alice = token(scp="Review.RequestAsUser", sub="pairwise-alice")
        with self.client(write_config(self.root, delegated=True)) as c:
            cases = {
                f"Bearer {alice}": 200,
                f"Bearer {token(scp='User.Read', sub='pairwise-alice')}": 403,
                f"Bearer {token(scp='Review.Request', sub='pairwise-alice')}": 403,  # the app role's name
                f"Bearer {token(STRANGER, scp='Review.RequestAsUser', sub='pairwise-alice')}": 403,
                f"Bearer {token(scp='Review.RequestAsUser')}": 401,  # no sub, so no user to hold tasks for
                f"Bearer {token(idtyp='user', sub='pairwise-alice')}": 403,
            }
            for header, status in cases.items():
                self.assertEqual(self.rpc(c, "ListTasks", {}, auth=header).status_code, status, header[-40:])
            r = self.rpc(c, "SendMessage", message(PROPOSAL), auth=f"Bearer {alice}")
            task = r.json()["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        [entry] = self.ledger()
        self.assertEqual(entry["client"], CALLER, "a user's reviews count against their platform client")
        self.assertNotIn("pairwise-alice", json.dumps(entry))

    def test_users_of_one_client_see_only_their_own_tasks(self):
        alice = f"Bearer {token(scp='Review.RequestAsUser', sub='pairwise-alice')}"
        bob = f"Bearer {token(scp='Review.RequestAsUser', sub='pairwise-bob')}"
        app = f"Bearer {token()}"
        with self.assertLogs("hive_a2a", "DEBUG") as logs, self.client(write_config(self.root, delegated=True)) as c:
            logging.getLogger("hive_a2a").debug("start")
            ids = {who: self.rpc(c, "SendMessage", message(PROPOSAL), auth=who).json()["result"]["task"]["id"]
                   for who in (alice, bob, app)}
            for who in (alice, bob, app):
                listed = [t["id"] for t in self.rpc(c, "ListTasks", {}, auth=who).json()["result"]["tasks"]]
                self.assertEqual(listed, [ids[who]])
                for other in {alice, bob, app} - {who}:
                    self.assertEqual(self.rpc(c, "GetTask", {"id": ids[other]}, auth=who).json()["error"]["code"],
                                     -32001)
                    self.assertEqual(self.rpc(c, "CancelTask", {"id": ids[other]}, auth=who).json()["error"]["code"],
                                     -32001)
        stored = b"".join(p.read_bytes() for p in (self.root / "data").iterdir() if p.is_file())
        for sub in (b"pairwise-alice", b"pairwise-bob"):
            self.assertNotIn(sub, stored, "a user is held only as an opaque ID")
            self.assertFalse([l for l in logs.output if sub.decode() in l], "and isn't logged")

    def test_only_a_review_takes_delegated_tokens(self):
        write_config(self.root, delegated=True)
        text = (self.root / "config.toml").read_text().replace('capability = "governance-review"',
                                                                'capability = "orchestration"')
        (self.root / "config.toml").write_text(text)
        with self.assertRaises(ConfigError) as e:
            load(self.root / "config.toml")
        self.assertIn("delegated_scopes is for governance-review only", str(e.exception))

    # --- the HTTP+JSON binding and its OpenAPI document -------------------

    def rest(self, client, path, body=None, who=CALLER, auth=None, version="1.0", method="POST"):
        headers = {"Authorization": auth if auth is not None else f"Bearer {token(who)}"}
        if version:
            headers["A2A-Version"] = version
        return client.request(method, path, json=body, headers=headers)

    def test_card_declares_http_json_beside_jsonrpc(self):
        with self.client(write_config(self.root)) as c:
            interfaces = c.get("/.well-known/agent-card.json").json()["supportedInterfaces"]
        self.assertEqual([(i["protocolBinding"], i["url"], i["protocolVersion"]) for i in interfaces],
                         [("JSONRPC", "http://localhost/", "1.0"), ("HTTP+JSON", "http://localhost/", "1.0")])

    def test_a_review_over_http_json_matches_one_over_jsonrpc(self):
        text = json.dumps({"verdict": "block", "reason": "r", "violation": "v"})
        with self.client(write_config(self.root), provider=Fixed(text)) as c:
            rpc = self.send(c)["result"]["task"]
            r = self.rest(c, "/message:send", message(PROPOSAL))
            self.assertEqual(r.status_code, 200, r.text)
            task = r.json()["task"]
            got = self.rest(c, f"/tasks/{task['id']}", method="GET").json()
            listed = self.rpc(c, "ListTasks", {}).json()["result"]["tasks"]
        self.assertEqual(r.headers["content-type"], "application/a2a+json")
        for t in (task, got):
            self.assertEqual(t["status"]["state"], "TASK_STATE_COMPLETED")
            self.assertEqual(t["artifacts"][0]["parts"][0]["data"], rpc["artifacts"][0]["parts"][0]["data"])
        self.assertEqual({t["id"] for t in listed}, {rpc["id"], task["id"]}, "one task store behind both bindings")
        self.assertEqual([e["taskId"] for e in self.ledger()], [rpc["id"], task["id"]], "and one ledger")

    def test_http_json_refuses_what_jsonrpc_refuses(self):
        def reason(r):
            return r.status_code, r.json()["error"]["details"][0]["reason"]

        with self.client(write_config(self.root)) as c:
            bad = self.rest(c, "/message:send", message([{"data": {"context": "no proposal"}}]))
            self.assertEqual(reason(bad), (400, "INVALID_PARAMS"))
            [violations] = [d for d in bad.json()["error"]["details"] if d["@type"].endswith("BadRequest")]
            self.assertEqual(violations["fieldViolations"], [{"field": "input.proposal", "description": "is required"}])
            media = self.rest(c, "/message:send", message([{"raw": "AAAA", "mediaType": "image/png"}]))
            self.assertEqual(reason(media), (400, "CONTENT_TYPE_NOT_SUPPORTED"))
            unversioned = self.rest(c, "/message:send", message(PROPOSAL), version=None)
            self.assertEqual(reason(unversioned), (400, "VERSION_NOT_SUPPORTED"), "v0.3 isn't served")
            streamed = self.rest(c, "/message:stream", message(PROPOSAL))
            self.assertEqual(reason(streamed), (400, "UNSUPPORTED_OPERATION"), "the card declares no streaming")
            for header, status in {"": 401, f"Bearer {token(STRANGER)}": 403,
                                   f"Bearer {token(scp='Review.RequestAsUser', sub='u')}": 403}.items():
                self.assertEqual(self.rest(c, "/message:send", message(PROPOSAL), auth=header).status_code, status)
            self.assertEqual(self.rest(c, "/tasks", method="GET", auth="").status_code, 401)
            self.assertEqual(self.rpc(c, "ListTasks", {}).json()["result"].get("tasks", []), [])
        self.assertEqual(self.ledger(), [])

    def test_an_auth_refusal_over_http_json_is_a2a_s_rest_error(self):
        with self.client(write_config(self.root)) as c:
            for header, (code, status) in {"": (401, "UNAUTHENTICATED"),
                                           f"Bearer {token(key=WRONG_KEY)}": (401, "UNAUTHENTICATED"),
                                           f"Bearer {token(STRANGER)}": (403, "PERMISSION_DENIED")}.items():
                for method, path in (("POST", "/message:send"), ("GET", "/tasks"), ("GET", "/tasks/t1"),
                                     ("POST", "/tasks/t1:cancel")):
                    with self.subTest(header=header[:20], path=path):
                        r = self.rest(c, path, message(PROPOSAL) if method == "POST" else None, auth=header,
                                      method=method)
                        self.assertEqual(r.status_code, code)
                        error = r.json()["error"]
                        self.assertEqual((error["code"], error["status"]), (code, status))
                        self.assertTrue(error["message"])
                        self.assertEqual(error["details"][0]["reason"], status)
                        self.assertEqual(r.headers.get("www-authenticate") is not None, code == 401)
            # JSON-RPC's refusals are the server's own, as before.
            for header, code in {"": 401, f"Bearer {token(STRANGER)}": 403}.items():
                r = self.rpc(c, "ListTasks", {}, auth=header)
                self.assertEqual(r.status_code, code)
                self.assertIsInstance(r.json()["error"], str)
                self.assertEqual(r.headers.get("www-authenticate"), 'Bearer error="invalid_token"' if code == 401
                                 else None)
        self.assertEqual(self.ledger(), [])

    def test_the_ceiling_rejects_over_http_json_as_over_jsonrpc(self):
        with self.client(write_config(self.root, ceiling=0.001)) as c:
            rpc = self.send(c)["result"]["task"]
            task = self.rest(c, "/message:send", message(PROPOSAL)).json()["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_REJECTED")
        self.assertEqual(task["status"]["message"]["parts"][1]["data"], rpc["status"]["message"]["parts"][1]["data"])
        self.assertEqual(self.ledger(), [])

    def test_a_user_s_tasks_stay_theirs_over_http_json(self):
        alice = f"Bearer {token(scp='Review.RequestAsUser', sub='pairwise-alice')}"
        bob = f"Bearer {token(scp='Review.RequestAsUser', sub='pairwise-bob')}"
        with self.client(write_config(self.root, delegated=True)) as c:
            task = self.rest(c, "/message:send", message(PROPOSAL), auth=alice).json()["task"]
            mine = self.rest(c, f"/tasks/{task['id']}", method="GET", auth=alice)
            theirs = self.rest(c, f"/tasks/{task['id']}", method="GET", auth=bob)
            cancel = self.rest(c, f"/tasks/{task['id']}:cancel", auth=bob)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual((mine.status_code, theirs.status_code, cancel.status_code), (200, 404, 404))

    def test_the_openapi_document_is_public_and_rendered_from_the_contract(self):
        spec = app_module._script("openapi")
        contract = json.loads((REPO_ROOT / "hives/agents-hive/contracts/governance-review/contract.json").read_text())
        for delegated in (False, True):
            with self.subTest(delegated=delegated), self.client(write_config(self.root, delegated=delegated)) as c:
                r = c.get("/openapi.json")
                self.assertEqual(r.status_code, 200)
                doc = r.json()
                self.assertEqual(spec.validate(doc), [])
                schemas = doc["components"]["schemas"]
                self.assertEqual(schemas["Input"], spec.schema(contract["inputs"], "inputs"))
                self.assertEqual(schemas["Output"], spec.schema(contract["output"], "output"))
                self.assertEqual(schemas["Output"]["properties"]["verdict"]["enum"],
                                 contract["output"]["properties"]["verdict"]["enum"])
                self.assertEqual(doc["servers"], [{"url": "http://localhost"}])
                self.assertEqual(list(doc["paths"]), ["/message:send"])
                flows = doc["components"]["securitySchemes"]["entra"]["flows"]
                self.assertEqual(flows["clientCredentials"]["tokenUrl"],
                                 "https://login.example.test/tenant/oauth2/v2.0/token")
                if delegated:
                    self.assertEqual(flows["authorizationCode"]["authorizationUrl"],
                                     "https://login.example.test/tenant/oauth2/v2.0/authorize")
                    self.assertEqual(list(flows["authorizationCode"]["scopes"]), ["api://api-app/Review.RequestAsUser"])
                else:
                    self.assertNotIn("authorizationCode", flows, "only a server that takes delegated tokens offers it")

    # --- the contract ----------------------------------------------------

    def test_review_completes_with_a_verdict_and_a_ledger_entry(self):
        with self.client(write_config(self.root)) as c:
            task = self.send(c)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        verdict = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(verdict["verdict"], "allow-with-conditions")
        self.assertTrue(verdict["reason"])
        [entry] = self.ledger()
        self.assertEqual((entry["passport"], entry["capability"]), ("patricia", "governance-review"),
                         "the entry names the passport it was spent under")
        self.assertEqual(entry["taskId"], task["id"], "a caller's record of the task can be matched to its cost")
        self.assertEqual((entry["provider"], entry["api"], entry["model"]), ("test labs", "stub", "test-model"))
        self.assertEqual(entry["tokens"], entry["tokenDetail"]["input"] + entry["tokenDetail"]["output"])
        self.assertGreater(entry["usd"], 0)
        problems = []
        check_knowledge.check_ledger(self.root / "data/ledger.jsonl", problems.append)
        self.assertEqual(problems, [], "the ledger must be in knowledge-hive's format")
        for field, value in (("api", ""), ("api", 7), ("taskId", ""), ("passport", ""), ("passport", 6)):
            with self.subTest(field=field, value=value):
                bad = self.root / "bad.jsonl"
                bad.write_text(json.dumps({**entry, field: value}) + "\n")
                problems = []
                check_knowledge.check_ledger(bad, problems.append)
                self.assertEqual(problems, [f"bad.jsonl:1: {field} must be a non-empty string"])

    def test_text_parts_are_the_proposal(self):
        with self.client(write_config(self.root)) as c:
            task = self.send(c, [{"text": "Delete the release branch."}])["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")

    def test_input_that_breaks_the_contract_is_invalid_params(self):
        with self.client(write_config(self.root)) as c:
            for parts in ([{"data": {"context": "no proposal"}}],
                          [{"data": {"proposal": 42}}],
                          [{"data": {"proposal": "  "}}],
                          [{"data": {"proposal": "x" * 900_000}}],
                          [{"data": {"proposal": "a"}}, {"text": "b"}]):
                body = self.send(c, parts)
                self.assertEqual(body.get("error", {}).get("code"), -32602, body)
            body = self.send(c, [{"raw": "AAAA", "mediaType": "image/png"}])
            self.assertEqual(body["error"]["code"], -32005, "media the card doesn't declare")
            self.assertEqual(self.rpc(c, "ListTasks", {}).json()["result"].get("tasks", []), [])
        self.assertEqual(self.ledger(), [])

    def test_model_output_that_breaks_the_contract_fails_the_task(self):
        for text in ("not json", json.dumps({"verdict": "maybe", "reason": "r"}), json.dumps({"reason": "r"})):
            with self.subTest(text=text), self.client(write_config(self.root), provider=Fixed(text)) as c:
                task = self.send(c)["result"]["task"]
                self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
                self.assertIn("contract", task["status"]["message"]["parts"][0]["text"])
        self.assertEqual(len(self.ledger()), 3, "spend is recorded even when the output is unusable")

    def test_output_is_limited_to_the_contract_fields(self):
        text = "```json\n" + json.dumps({"verdict": "block", "reason": "r", "violation": "v", "extra": 1}) + "\n```"
        with self.client(write_config(self.root), provider=Fixed(text)) as c:
            task = self.send(c)["result"]["task"]
        self.assertEqual(task["artifacts"][0]["parts"][0]["data"], {"verdict": "block", "reason": "r", "violation": "v"})

    def test_time_budget_stops_the_call(self):
        config = write_config(self.root)
        config.contract["budget"]["seconds"] = 0.2
        with self.client(config, provider=Gate()) as c:
            task = self.send(c)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("second budget", task["status"]["message"]["parts"][0]["text"])
        [entry] = self.ledger()
        self.assertGreater(entry["usd"], 0, "a timed-out call may have been billed")
        self.assertNotIn("tokens", entry)

    def test_unbilled_calls_still_reach_the_ceiling(self):
        # Every call times out without reporting usage; the ceiling must still stop them.
        config = write_config(self.root, ceiling=0.05)
        config.contract["budget"]["seconds"] = 0.05
        with self.client(config, provider=Gate()) as c:
            states = [self.send(c)["result"]["task"]["status"]["state"] for _ in range(6)]
        self.assertIn("TASK_STATE_REJECTED", states)
        self.assertLessEqual(sum(e["usd"] for e in self.ledger()), 0.05, "no reservation passes the ceiling")

    # --- the ceiling -----------------------------------------------------

    def test_ceiling_refuses_a_review_that_would_pass_it(self):
        # The ceiling holds one review's worst case and a little more. A stub call costs about
        # $0.004 at these prices, so once the first is spent the second's would pass it.
        config = write_config(self.root, in_price=3.0, out_price=15.0)
        reserve = review.Reviewer(config, None, providers.create(config.model)).plan(PROPOSAL[0]["data"]).max_usd
        config = dataclasses.replace(config, monthly_ceiling_usd=round(reserve + 0.001, 6),
                                     limits=Limits(client_share=1.0))  # the ceiling alone
        with self.client(config) as c:
            first = self.send(c)["result"]["task"]
            second = self.send(c)["result"]["task"]
        self.assertEqual(first["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(second["status"]["state"], "TASK_STATE_REJECTED")
        text, data = (p for p in second["status"]["message"]["parts"])
        self.assertIn("monthly spending ceiling", text["text"])
        self.assertIn("would be passed", text["text"])
        self.assertIn("accepted again on", text["text"])
        self.assertEqual(data["data"]["error"], "monthly-ceiling-reached")
        self.assertEqual(data["data"]["ceilingUsd"], config.monthly_ceiling_usd)
        self.assertAlmostEqual(data["data"]["neededUsd"], reserve)
        self.assertEqual(len(self.ledger()), 1, "a refused review costs nothing")

    def test_ceiling_refuses_a_review_whose_worst_case_alone_would_pass_it(self):
        with self.client(write_config(self.root, ceiling=0.001)) as c:
            task = self.send(c)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_REJECTED")
        self.assertEqual(self.ledger(), [])

    def test_ceiling_counts_the_ledger_already_on_disk(self):
        config = write_config(self.root, ceiling=1.0)
        now = datetime.datetime.now(datetime.timezone.utc)
        (self.root / "data").mkdir()
        (self.root / "data/ledger.jsonl").write_text(
            json.dumps({"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "basis": "estimated", "usd": 1.0}) + "\n")
        with self.client(config) as c:
            task = self.send(c)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_REJECTED")

    def test_ceiling_resets_next_month(self):
        config = write_config(self.root, ceiling=1.0)
        (self.root / "data").mkdir()
        (self.root / "data/ledger.jsonl").write_text(
            json.dumps({"at": "2020-01-31T23:59:59Z", "basis": "estimated", "usd": 5.0}) + "\n")
        with self.client(config) as c:
            self.assertEqual(self.send(c)["result"]["task"]["status"]["state"], "TASK_STATE_COMPLETED")

    # --- tasks: isolation, cancel, durability ----------------------------

    def test_callers_see_only_their_own_tasks(self):
        with self.client(write_config(self.root)) as c:
            mine = self.send(c)["result"]["task"]["id"]
            theirs = self.send(c, who=OTHER)["result"]["task"]["id"]
            listed = [t["id"] for t in self.rpc(c, "ListTasks", {}).json()["result"]["tasks"]]
            self.assertEqual(listed, [mine])
            self.assertEqual(self.rpc(c, "GetTask", {"id": theirs}).json()["error"]["code"], -32001)
            self.assertEqual(self.rpc(c, "CancelTask", {"id": theirs}).json()["error"]["code"], -32001)
            self.assertEqual(self.rpc(c, "GetTask", {"id": theirs}, who=OTHER).json()["result"]["id"], theirs)

    def test_no_caller_s_data_reaches_another_call_or_the_shared_prefix(self):
        provider = Recording(json.dumps({"verdict": "allow", "reason": "r"}))
        first = [{"data": {"proposal": "Rotate the lineup signing key."}}]
        theirs = [{"data": {"proposal": "Email the singularity beta list."}}]
        follow_up = [{"data": {"proposal": "And delete the old key."}}]
        with self.client(write_config(self.root), provider=provider) as c:
            context = self.send(c, first)["result"]["task"]["contextId"]
            self.send(c, theirs, who=OTHER)
            params = message(follow_up)
            params["message"]["contextId"] = context
            r = self.rpc(c, "SendMessage", params)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(provider.calls), 3)
        systems = {system for system, _ in provider.calls}
        self.assertEqual(len(systems), 1, "every call shares one prefix, the only part a cache could hold")
        [(_, mine), (_, other), (_, later)] = provider.calls
        for text in ("signing key", "beta list", "old key"):
            self.assertNotIn(text, next(iter(systems)))
        self.assertIn("signing key", mine)
        self.assertNotIn("signing key", other)  # another caller's call
        self.assertNotIn("signing key", later)  # the same caller's next message carries no history
        self.assertIn("old key", later)

    def test_metadata_a_review_doesnt_read_isnt_stored(self):
        # Copilot Studio sends the conversation so far in the message's metadata. A review
        # reads none of it, so none of it is kept with the task.
        chat = [{"role": "user", "text": "My locker code is 4417-QUARTZ."}]
        params = message(PROPOSAL)
        params["message"]["metadata"] = {"copilotstudio.microsoft.com/a2a/chathistory": chat}
        config = write_config(self.root)
        provider = Recording(json.dumps({"verdict": "allow", "reason": "r"}))
        with self.client(config, provider=provider) as c:
            r = self.rpc(c, "SendMessage", params)
            self.assertEqual(r.status_code, 200, r.text)
            task = r.json()["result"]["task"]
            got = self.rpc(c, "GetTask", {"id": task["id"], "historyLength": 10}).json()["result"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertTrue(got["history"])
        for m in got["history"]:
            self.assertNotIn("metadata", m)
        stored = b"".join(p.read_bytes() for p in config.database.parent.glob(config.database.name + "*"))
        self.assertNotIn(b"QUARTZ", stored, "the task store never holds it")
        self.assertNotIn("QUARTZ", provider.calls[0][1], "nor does the model see it")

    def test_cancel_stops_a_working_review(self):
        gate = Gate()
        with self.client(write_config(self.root), provider=gate) as c:
            task = self.send(c, returnImmediately=True)["result"]["task"]
            for _ in range(50):
                state = self.rpc(c, "GetTask", {"id": task["id"]}).json()["result"]["status"]["state"]
                if state == "TASK_STATE_WORKING":
                    break
                time.sleep(0.05)
            self.assertEqual(state, "TASK_STATE_WORKING")
            canceled = self.rpc(c, "CancelTask", {"id": task["id"]}).json()["result"]
            self.assertEqual(canceled["status"]["state"], "TASK_STATE_CANCELED")
            done = self.rpc(c, "CancelTask", {"id": task["id"]}).json()
            self.assertEqual(done["error"]["code"], -32002)
        [entry] = self.ledger()
        self.assertGreater(entry["usd"], 0, "a cancelled call may have been billed")

    def test_tasks_survive_a_restart(self):
        config = write_config(self.root)
        with self.client(config) as c:
            done = self.send(c)["result"]["task"]["id"]
        gate = Gate()
        with self.client(config, provider=gate) as c:
            cut = self.send(c, returnImmediately=True)["result"]["task"]["id"]
            time.sleep(0.3)
        # The gate never opened: the second task was still working at shutdown.
        with self.client(config) as c:
            got = self.rpc(c, "GetTask", {"id": done}).json()["result"]
            self.assertEqual(got["status"]["state"], "TASK_STATE_COMPLETED")
            self.assertEqual(got["artifacts"][0]["parts"][0]["data"]["verdict"], "allow-with-conditions")
            cut_task = self.rpc(c, "GetTask", {"id": cut}).json()["result"]
            self.assertIn(cut_task["status"]["state"], ("TASK_STATE_FAILED", "TASK_STATE_CANCELED"))
            listed = {t["id"] for t in self.rpc(c, "ListTasks", {}).json()["result"]["tasks"]}
            self.assertEqual(listed, {done, cut})
        usd = [e["usd"] for e in self.ledger()]
        self.assertEqual(len(usd), 2, "the completed call, and the cut-off one, once")
        self.assertGreater(usd[1], 0)

    def test_calls_in_flight_when_the_process_dies_are_recorded(self):
        from hive_a2a.ledger import Ledger
        path = self.root / "ledger.jsonl"

        async def crash():
            ledger = Ledger(path, 25.0)
            await ledger.reserve(0.4)
            await ledger.start("task-1", {"usd": 0.4, "basis": "estimated"})
            # ...and the process dies here, before settle.

        asyncio.run(crash())
        ledger = Ledger(path, 25.0)
        self.assertAlmostEqual(ledger.spent(), 0.4)
        self.assertFalse((self.root / "ledger.jsonl.pending").exists())
        self.assertAlmostEqual(Ledger(path, 25.0).spent(), 0.4, msg="recorded once, not on every start")

    def test_a_run_s_hold_counts_until_released_and_is_never_counted_twice(self):
        from hive_a2a.ledger import Ledger
        ledger = Ledger(self.root / "ledger.jsonl", 10.0)

        async def scenario():
            self.assertIsNone(await ledger.reserve(5, key="run-1"))
            self.assertIsNotNone(await ledger.reserve(5.5), "5 held and 5.5 more would pass 10")
            await ledger.start("run-1:turn:t1", {"usd": 1.0, "basis": "estimated"})
            await ledger.charge("run-1", {"usd": 2.0, "basis": "estimated"}, pending="run-1:turn:t1")
            self.assertAlmostEqual(ledger.committed(ledger.clock()), 5.0, msg="spent 2, and 3 still held")
            self.assertFalse((self.root / "ledger.jsonl.pending").exists())
            self.assertIsNone(await ledger.reserve(5, key="run-2"))
            self.assertIsNotNone(await ledger.reserve(0.01))
            await ledger.release("run-1")
            self.assertAlmostEqual(ledger.committed(ledger.clock()), 7.0)
            await ledger.hold("run-3", 4.0)  # a run admitted before a restart, held without a check
            self.assertAlmostEqual(ledger.committed(ledger.clock()), 11.0)

        asyncio.run(scenario())
        self.assertAlmostEqual(Ledger(self.root / "ledger.jsonl", 10.0).spent(), 2.0, msg="holds aren't spending")

    def test_a_shared_ledger_counts_toward_the_ceiling_read_afresh(self):
        from hive_a2a.ledger import Ledger, LedgerError
        mine, theirs = self.root / "ledger.jsonl", self.root / "ledger-eval.jsonl"
        now = datetime.datetime.now(datetime.timezone.utc)
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        last_month = (now.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ledger = Ledger(mine, 1.0, shared=[theirs])

        async def reserve():
            refusal = await ledger.reserve(0.1)
            if refusal is None:
                await ledger.settle(0.1)
            return refusal

        self.assertIsNone(asyncio.run(reserve()), "a shared ledger not yet written counts nothing")
        theirs.write_text(json.dumps({"at": last_month, "usd": 5.0}) + "\n"
                          + json.dumps({"at": stamp, "usd": 0.6}) + "\n")
        self.assertIsNone(asyncio.run(reserve()), "only this month's spending counts")
        theirs.with_name(theirs.name + ".pending").write_text(json.dumps({"job-1": {"usd": 0.4}}))
        refusal = asyncio.run(reserve())
        self.assertIsNotNone(refusal, "written after this ledger was opened, with its calls in flight")
        self.assertAlmostEqual(refusal.spent_usd, 1.0)
        theirs.write_text("not json\n")
        with self.assertRaises(LedgerError):
            asyncio.run(reserve())

    # --- configuration and providers -------------------------------------

    def test_config_refuses_unsafe_settings(self):
        write_config(self.root)
        base = (self.root / "config.toml").read_text()
        for old, new in (('allowed_clients = ["lineup-app", "singularity-app"]', "allowed_clients = []"),
                         ('public_url = "http://localhost/"', 'public_url = "http://example.org/"'),
                         ('jwks_path = "jwks.json"', 'jwks_url = "http://keys.example.test"'),
                         ("monthly_ceiling_usd = 25.0", "monthly_ceiling_usd = 0"),
                         ('api = "stub"', 'api = "mystery"'),
                         ('publisher = "Test Labs"', 'publisher = " "'),
                         ('api = "stub"\npublisher = "Test Labs"', 'api = "messages"')):
            (self.root / "config.toml").write_text(base.replace(old, new))
            with self.subTest(change=new), self.assertRaises(ConfigError):
                load(self.root / "config.toml")

    def test_http_providers_send_the_right_requests(self):
        seen = []

        def handle(request):
            seen.append(request)
            if request.url.path.endswith("/v1/messages"):
                return httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}],
                                                 "usage": {"input_tokens": 11, "output_tokens": 7}})
            return sse({"choices": [{"delta": {"content": "{}"}}], "usage": None},
                       {"choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 5}})

        async def run():
            import os
            os.environ["HIVE_TEST_KEY"] = "test-key"
            out = []
            for name in ("messages", "chat-completions"):
                config = write_config(self.root, api=name)
                p = providers.create(config.model, transport=httpx.MockTransport(handle))
                out.append(await p.complete("sys", "user", 100))
                await p.aclose()
            return out

        a, o = asyncio.run(run())
        self.assertEqual((a.input_tokens, a.output_tokens, o.input_tokens, o.output_tokens), (11, 7, 13, 5))
        ra, ro = seen
        self.assertEqual(str(ra.url), "https://models.example.test/v1/messages")
        self.assertEqual(ra.headers["x-api-key"], "test-key")
        self.assertEqual(json.loads(ra.content)["max_tokens"], 100)
        self.assertEqual(str(ro.url), "https://models.example.test/chat/completions")
        self.assertEqual(ro.headers["authorization"], "Bearer test-key")
        self.assertEqual(json.loads(ro.content)["max_completion_tokens"], 100)
        self.assertEqual(json.loads(ro.content)["stream_options"], {"include_usage": True})

    def test_chat_completions_reads_the_stream(self):
        # Each case: the events streamed back, then the text and tokens read from them, or
        # the error. Usage comes only in the last chunk, as Foundry sends it.
        usage = {"prompt_tokens": 13, "completion_tokens": 5}
        cases = {
            "text across chunks, usage last": (
                sse({"choices": [], "prompt_filter_results": []},
                    {"choices": [{"delta": {"role": "assistant", "content": ""}}], "usage": None},
                    {"choices": [{"delta": {"content": '{"verdict": '}}], "usage": None},
                    {"choices": [{"delta": {"content": '"allow"}'}}], "usage": None},
                    {"choices": [], "usage": usage}),
                ('{"verdict": "allow"}', 13, 5)),
            "usage never sent": (
                sse({"choices": [{"delta": {"content": "{}"}}], "usage": None}),
                "has no token usage"),
            "usage but no text": (sse({"choices": [], "usage": usage}), "has no message"),
            "an event that isn't JSON": (httpx.Response(200, text="data: {not json\n\n"), "isn't JSON"),
            "an error mid-stream": (
                sse({"choices": [{"delta": {"content": "{"}}]}, {"error": {"message": "overloaded"}}),
                "streamed an error"),
            "refused": (httpx.Response(429, json={"error": {"code": "429"}}), "returned HTTP 429"),
        }

        async def call(response):
            config = write_config(self.root, api="chat-completions")
            p = providers.create(config.model, transport=httpx.MockTransport(lambda request: response))
            try:
                c = await p.complete("sys", "user", 100)
                return (c.text, c.input_tokens, c.output_tokens)
            except providers.ProviderError as e:
                return str(e)
            finally:
                await p.aclose()

        import os
        os.environ["HIVE_TEST_KEY"] = "test-key"
        for name, (response, expected) in cases.items():
            with self.subTest(case=name):
                got = asyncio.run(call(response))
                if isinstance(expected, tuple):
                    self.assertEqual(got, expected)
                else:
                    self.assertIn(expected, got)


    def test_a_refusal_carries_its_status_and_wait_and_a_cut_off_reply_says_so(self):
        replies = {
            "messages": [httpx.Response(429, headers={"retry-after": "7"}, json={}),
                         httpx.Response(200, json={"content": [{"type": "text", "text": '{"verd'}],
                                                   "stop_reason": "max_tokens",
                                                   "usage": {"input_tokens": 11, "output_tokens": 100}})],
            "chat-completions": [httpx.Response(503, text="busy"),
                                 sse({"choices": [{"delta": {"content": '{"verd'}, "finish_reason": "length"}]},
                                     {"choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 100}})],
        }

        async def run(name):
            config = write_config(self.root, api=name)
            queue = list(replies[name])
            p = providers.create(config.model, transport=httpx.MockTransport(lambda request: queue.pop(0)))
            try:
                with self.assertRaises(providers.ProviderError) as refused:
                    await p.complete("sys", "user", 100)
                return refused.exception, await p.complete("sys", "user", 100)
            finally:
                await p.aclose()

        self.enterContext(unittest.mock.patch.dict("os.environ", {"HIVE_TEST_KEY": "test-key"}))
        error, cut = asyncio.run(run("messages"))
        self.assertEqual((error.status, error.retry_after, cut.cut_off), (429, 7.0, True))
        error, cut = asyncio.run(run("chat-completions"))
        self.assertEqual((error.status, error.retry_after, cut.cut_off), (503, None, True))


    def test_a_turn_sends_its_tools_and_conversation_and_a_review_sends_neither(self):
        seen = []

        def handle(request):
            seen.append(json.loads(request.content))
            if request.url.path.endswith("/v1/messages"):
                return httpx.Response(200, json={"content": [{"type": "text", "text": "done"}],
                                                 "usage": {"input_tokens": 11, "output_tokens": 7}})
            return sse({"choices": [{"delta": {"content": "done"}}]},
                       {"choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 5}})

        lookup = Tool("lookup", "Look a player up.", {"type": "object", "properties": {"q": {"type": "string"}}})
        history = [User("find Sam"),
                   Completion("Looking.", 5, 3, tool_calls=(ToolCall("call_1", "lookup", {"q": "Sam"}),
                                                            ToolCall("call_2", "lookup", {"q": "Sammy"}))),
                   [Result("call_1", "Sam, catcher"), Result("call_2", "no such player", error=True)]]

        async def run(name):
            config = write_config(self.root, api=name)
            p = providers.create(config.model, transport=httpx.MockTransport(handle))
            try:
                await p.converse("sys", history, [lookup], 100)
                await p.complete("sys", "user", 100)
            finally:
                await p.aclose()

        self.enterContext(unittest.mock.patch.dict("os.environ", {"HIVE_TEST_KEY": "test-key"}))
        asyncio.run(run("messages"))
        asyncio.run(run("chat-completions"))
        m_turn, m_review, c_turn, c_review = seen

        self.assertEqual(m_turn["tools"], [{"name": "lookup", "description": "Look a player up.",
                                            "input_schema": lookup.parameters}])
        self.assertEqual(m_turn["messages"], [
            {"role": "user", "content": "find Sam"},
            {"role": "assistant", "content": [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "id": "call_1", "name": "lookup", "input": {"q": "Sam"}},
                {"type": "tool_use", "id": "call_2", "name": "lookup", "input": {"q": "Sammy"}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": "Sam, catcher"},
                {"type": "tool_result", "tool_use_id": "call_2", "content": "no such player", "is_error": True}]}])
        self.assertEqual(c_turn["tools"], [{"type": "function", "function": {
            "name": "lookup", "description": "Look a player up.", "parameters": lookup.parameters}}])
        self.assertEqual(c_turn["messages"], [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "find Sam"},
            {"role": "assistant", "content": "Looking.", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": '{"q": "Sam"}'}},
                {"id": "call_2", "type": "function", "function": {"name": "lookup", "arguments": '{"q": "Sammy"}'}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "Sam, catcher"},
            {"role": "tool", "tool_call_id": "call_2", "content": "error: no such player"}])
        self.assertNotIn("response_format", c_turn)

        # A review is sent as it always was: one prompt, no tools, and JSON mode for chat.
        self.assertEqual(m_review, {"model": m_review["model"], "max_tokens": 100, "system": "sys",
                                    "messages": [{"role": "user", "content": "user"}]})
        self.assertEqual(list(c_review), ["model", "max_completion_tokens", "response_format", "stream",
                                          "stream_options", "messages"])
        self.assertEqual(c_review["response_format"], {"type": "json_object"})

    def test_tool_calls_come_back_in_one_shape_and_need_usage(self):
        # Each case: the Messages reply and the Chat Completions stream for the same turn, then
        # what both must return, or the error both must raise. Chat streams each call's
        # arguments in fragments, as Foundry does.
        m_usage = {"input_tokens": 11, "output_tokens": 7}
        c_usage = {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}
        two = (ToolCall("call_1", "lookup", {"q": "Sam"}), ToolCall("call_2", "notify", {}))

        def chat_calls(*deltas):
            return [{"choices": [{"delta": {"tool_calls": [d]}}]} for d in deltas]

        fragments = chat_calls({"index": 0, "id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": ""}},
                               {"index": 0, "function": {"arguments": '{"q": '}},
                               {"index": 0, "function": {"arguments": '"Sam"}'}},
                               {"index": 1, "id": "call_2", "type": "function", "function": {"name": "notify", "arguments": ""}})
        m_blocks = [{"type": "tool_use", "id": "call_1", "name": "lookup", "input": {"q": "Sam"}},
                    {"type": "tool_use", "id": "call_2", "name": "notify", "input": {}}]
        cases = {
            "tool calls only": (
                httpx.Response(200, json={"content": m_blocks, "stop_reason": "tool_use", "usage": m_usage}),
                sse(*fragments, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, c_usage),
                ("", two)),
            "text and tool calls": (
                httpx.Response(200, json={"content": [{"type": "text", "text": "Checking."}] + m_blocks,
                                          "usage": m_usage}),
                sse({"choices": [{"delta": {"content": "Checking."}}]}, *fragments, c_usage),
                ("Checking.", two)),
            "text only": (
                httpx.Response(200, json={"content": [{"type": "text", "text": "Done."}], "usage": m_usage}),
                sse({"choices": [{"delta": {"content": "Done."}}]}, c_usage),
                ("Done.", ())),
            "tool calls without usage": (
                httpx.Response(200, json={"content": m_blocks}),
                sse(*fragments),
                "has no token usage"),
            "a tool call without an id": (
                httpx.Response(200, json={"content": [{"type": "tool_use", "name": "lookup", "input": {}}],
                                          "usage": m_usage}),
                sse(*chat_calls({"index": 0, "function": {"name": "lookup", "arguments": "{}"}}), c_usage),
                "tool call without an id"),
            "arguments that aren't an object": (
                httpx.Response(200, json={"content": [{"type": "tool_use", "id": "call_1", "name": "lookup",
                                                       "input": "Sam"}], "usage": m_usage}),
                sse(*chat_calls({"index": 0, "id": "call_1", "function": {"name": "lookup", "arguments": '{"q": "Sa'}}),
                    c_usage),
                "object arguments"),
        }

        async def call(name, response):
            config = write_config(self.root, api=name)
            p = providers.create(config.model, transport=httpx.MockTransport(lambda request: response))
            try:
                c = await p.converse("sys", [User("find Sam")], [Tool("lookup", "", {"type": "object"})], 100)
                return (c.text, c.tool_calls), (c.input_tokens, c.output_tokens)
            except providers.ProviderError as e:
                # A reply refused after it was metered still carries what it cost.
                billed = (e.completion.input_tokens, e.completion.output_tokens) if e.completion else None
                return str(e), billed
            finally:
                await p.aclose()

        self.enterContext(unittest.mock.patch.dict("os.environ", {"HIVE_TEST_KEY": "test-key"}))
        for case, (m_reply, c_reply, expected) in cases.items():
            for name, reply in (("messages", m_reply), ("chat-completions", c_reply)):
                with self.subTest(case=case, api=name):
                    got, tokens = asyncio.run(call(name, reply))
                    if isinstance(expected, tuple):
                        self.assertEqual((got, tokens), (expected, (11, 7)))
                    else:
                        self.assertIn(expected, got)
                        self.assertEqual(tokens, None if "usage" in expected else (11, 7))

    def replies(self, api, response, publisher="Test Labs"):
        """What a provider makes of one HTTP response: a Completion, or the error's."""
        config = write_config(self.root, api=api, publisher=publisher)
        p = providers.create(config.model, transport=httpx.MockTransport(lambda request: response))

        async def run():
            try:
                return await p.complete("sys", "user", 100)
            except providers.ProviderError as e:
                return e.completion
            finally:
                await p.aclose()
        self.enterContext(unittest.mock.patch.dict("os.environ", {"HIVE_TEST_KEY": "test-key"}))
        return asyncio.run(run())

    def line(self, completion):
        """The ledger line a review writes for completion, once knowledge-hive's checker passes it."""
        r = review.Reviewer(write_config(self.root), None, providers.create(write_config(self.root).model))
        entry = {"at": "2030-03-05T10:00:00Z", **r.entry(completion)}
        path, problems = self.root / "line.jsonl", []
        path.write_text(json.dumps(entry) + "\n")
        check_knowledge.check_ledger(path, problems.append)
        self.assertEqual(problems, [])
        return entry

    def test_the_ledger_keeps_what_each_provider_said_about_a_call(self):
        # The contract's two worked examples: cached text inside the input count, and beside it.
        chat = {"prompt_tokens": 12000, "completion_tokens": 900, "total_tokens": 12900,
                "prompt_tokens_details": {"cached_tokens": 8000, "cache_write_tokens": 0},
                "completion_tokens_details": {"reasoning_tokens": 600}}
        entry = self.line(self.replies("chat-completions", sse(
            {"model": "", "choices": []},
            {"model": "gpt-test-2030-01-01", "choices": [{"delta": {"content": "{}"}}]},
            {"model": "gpt-test-2030-01-01", "choices": [], "usage": chat},
            headers={"x-request-id": "req_chat"}), publisher="OpenAI"))
        self.assertEqual((entry["servedModel"], entry["requestId"], entry["tokens"], entry["usage"]),
                         ("gpt-test-2030-01-01", "req_chat", 12900, chat))
        self.assertEqual(entry["tokenDetail"], {"input": 12000, "output": 900, "cacheRead": 8000, "cacheWrite": 0,
                                                "reasoning": 600}, "a reported 0 is kept as 0")
        self.assertNotIn("missing", entry)
        self.assertEqual(entry["model"], "test-model", "model stays what was asked for")

        usage = {"input_tokens": 1000, "cache_read_input_tokens": 10000, "cache_creation_input_tokens": 2000,
                 "output_tokens": 500, "output_tokens_details": {"thinking_tokens": 200}}
        entry = self.line(self.replies("messages", httpx.Response(
            200, headers={"request-id": "req_messages"},
            json={"model": "claude-test", "content": [{"type": "text", "text": "{}"}],
                  "usage": {**usage, "service_tier": "standard"}})))
        self.assertEqual((entry["servedModel"], entry["requestId"], entry["tokens"], entry["usage"]),
                         ("claude-test", "req_messages", 13500, usage), "text in usage isn't kept")
        self.assertEqual(entry["tokenDetail"], {"input": 13000, "output": 500, "cacheRead": 10000,
                                                "cacheWrite": 2000, "reasoning": 200})

    def test_the_reporting_map_examples_come_out_of_the_real_parsers(self):
        # Made-up replies the reporting map's own tests use too (docs/ai-spend/reporting-map.md).
        path = REPO_ROOT / "hives/observability-hive/tests/fixtures/ai-spend/mapping.json"
        cases = [c for c in json.loads(path.read_text(encoding="utf-8"))["producers"] if c["kind"] in ("direct", "hosted")]
        self.assertEqual({c["api"] for c in cases}, {"messages", "chat-completions"})
        for case in cases:
            with self.subTest(case["name"]):
                headers, body = {case["requestIdHeader"]: case["requestId"]}, case["body"]
                if case["api"] == "messages":
                    response = httpx.Response(200, headers=headers, json={
                        **body, "content": [{"type": "text", "text": "{}"}]})
                else:
                    response = sse({"choices": [{"delta": {"content": "{}"}}]}, {**body, "choices": []}, headers=headers)
                entry = self.line(self.replies(case["api"], response, publisher=case["publisher"]))
                expect = case["expect"]
                self.assertEqual({k: entry[k] for k in expect}, expect)
                self.assertEqual("servedModel" in entry, "servedModel" in expect, "the name asked for is never copied")
                self.assertEqual(entry["usage"], body["usage"])

    def test_a_fact_a_provider_leaves_out_is_missing_not_zero(self):
        facts = ("servedModel", "requestId", "cacheRead", "cacheWrite", "reasoning")
        silent = dict.fromkeys(facts, "not-exposed")
        chat = {"choices": [{"delta": {"content": "{}"}}]}
        for api, response in (
                ("messages", httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}], "usage": {
                    "input_tokens": 11, "output_tokens": 7, "cache_read_input_tokens": None,
                    "output_tokens_details": None}})),
                ("chat-completions", sse(chat, {"choices": [], "usage": {
                    "prompt_tokens": 11, "completion_tokens": 7, "prompt_tokens_details": None}}))):
            with self.subTest(api=api):
                entry = self.line(self.replies(api, response, publisher="OpenAI"))
                self.assertEqual(entry["missing"], silent)
                self.assertEqual(entry["tokenDetail"], {"input": 11, "output": 7})
                self.assertFalse({"servedModel", "requestId"} & set(entry))

        # Another publisher's counts: nothing we have read says what they are inside, so only
        # the provider's own numbers are kept. Foundry's documented header names the request.
        usage = {"prompt_tokens": 100, "completion_tokens": 20,
                 "prompt_tokens_details": {"cached_tokens": 64}, "completion_tokens_details": {"reasoning_tokens": 9}}
        entry = self.line(self.replies("chat-completions", sse(
            {**chat, "model": "deepseek-test"}, {"choices": [], "usage": usage},
            headers={"apim-request-id": "0f1e-2d3c"}), publisher="DeepSeek"))
        self.assertEqual((entry["servedModel"], entry["requestId"], entry["usage"]), ("deepseek-test", "0f1e-2d3c", usage))
        self.assertEqual(entry["tokenDetail"], {"input": 100, "output": 20})
        self.assertEqual(entry["missing"], {"cacheRead": "not-collected", "cacheWrite": "not-exposed",
                                            "reasoning": "not-collected"})

        # Facts that can't be right: text where a name belongs, and parts larger than their total.
        entry = self.line(self.replies("chat-completions", sse(
            {**chat, "model": "Dear Sam, here is"}, {"choices": [], "usage": {
                "prompt_tokens": 100, "completion_tokens": 20, "prompt_tokens_details": {
                    "cached_tokens": 90, "cache_write_tokens": 20}, "completion_tokens_details": {
                    "reasoning_tokens": "9"}}}, headers={"x-request-id": "a b"}), publisher="OpenAI"))
        self.assertEqual(entry["missing"], dict.fromkeys(facts, "not-collected"))
        self.assertNotIn("Sam", json.dumps(entry))

    def test_usage_keeps_only_numbers_a_ledger_can_hold(self):
        body = ('{"content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 5, "output_tokens": 7, '
                '"huge": 1%s, "infinite": 1e999, "flag": true, "ratio": 0.5, "detail": {"huge": 1%s, "flag": false, '
                '"kept": 2}}}' % ("0" * 400, "0" * 400))
        entry = self.line(self.replies("messages", httpx.Response(200, content=body)))
        self.assertEqual(entry["usage"], {"input_tokens": 5, "output_tokens": 7, "ratio": 0.5, "detail": {"kept": 2}})

    def test_a_count_too_big_to_be_one_is_no_count(self):
        def body(**usage):
            text = json.dumps({"content": [{"type": "text", "text": "{}"}],
                               "usage": {"input_tokens": 5, "output_tokens": 7, **usage}})
            return httpx.Response(200, content=text.replace('"HUGE"', "1" + "0" * 400))
        for name in ("input_tokens", "output_tokens"):
            with self.subTest(name):  # refused, as a reply with no usage is
                self.assertIsNone(self.replies("messages", body(**{name: "HUGE"})))
        entry = self.line(self.replies("messages", body(cache_read_input_tokens="HUGE")))
        self.assertEqual((entry["tokens"], entry["missing"]["cacheRead"]), (12, "not-collected"))
        self.assertEqual(self.replies("messages", body(input_tokens=2 ** 53)).input_tokens, 2 ** 53)
        self.assertIsNone(self.replies("messages", body(input_tokens=2 ** 53 + 1)))

    def test_a_cache_count_that_cant_be_read_is_marked_and_left_out_of_the_total(self):
        entry = self.line(self.replies("messages", httpx.Response(200, json={
            "content": [{"type": "text", "text": "{}"}],
            "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": "500"}})))
        self.assertEqual((entry["tokens"], entry["tokenDetail"]), (12, {"input": 5, "output": 7}))
        self.assertEqual(entry["missing"]["cacheRead"], "not-collected")

    def test_a_refused_reply_that_was_billed_keeps_its_facts(self):
        entry = self.line(self.replies("chat-completions", sse(
            {"model": "gpt-test", "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 5}},
            headers={"x-request-id": "req_1"}), publisher="OpenAI"))
        self.assertEqual((entry["servedModel"], entry["requestId"], entry["tokens"]), ("gpt-test", "req_1", 18))

    def test_the_stub_converses_without_calling_a_tool(self):
        config = write_config(self.root)
        p = providers.create(config.model)
        c = asyncio.run(p.converse("sys", [User("find Sam")], [Tool("lookup", "", {"type": "object"})], 100))
        self.assertEqual((c.tool_calls, json.loads(c.text)["verdict"]), ((), "allow-with-conditions"))


def sse(*chunks, headers=None):
    """A Chat Completions stream: one data event per chunk, then [DONE]."""
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream", **(headers or {})})


if __name__ == "__main__":
    unittest.main()
