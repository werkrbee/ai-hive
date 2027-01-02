# hive_a2a: a reference A2A server

`hive_a2a` serves one execution contract of one House persona over
[A2A](https://a2a-protocol.org) v1.0. It is configured for Patricia's
`governance-review`: another agent sends a proposal and gets back a verdict
(`allow`, `allow-with-conditions` or `block`) in the contract's output shape. A reviewer
is also served over A2A's HTTP+JSON binding, described in an OpenAPI document
([HTTP+JSON](#httpjson), below), and over MCP, as one read-only tool ([MCP](#mcp),
below). The same server, configured for Barry's `orchestration`, runs a goal as an agent
loop on the workflows-hive engine ([Orchestration](#orchestration), below).

It is built on the official [A2A Python SDK](https://github.com/a2aproject/a2a-python)
and needs Python 3.13 and the packages in `requirements.txt`. This directory is the
one place in the repo that isn't standard-library Python.

## What it does

**Protocol.** The JSON-RPC binding, at the path of `server.public_url`, and for a reviewer
also the HTTP+JSON binding at the same path. It supports `SendMessage`, `GetTask`,
`ListTasks` and `CancelTask`. Streaming and push notifications aren't offered, and the
card says so. The Agent Card is served at
`/.well-known/agent-card.json`. It is rendered by `scripts/agent_card.py` from
`cards/<persona>/card.json` and the contract, then given this endpoint's URL and an
OAuth2 client-credentials security scheme.

**Security.** Every request except the cards, the OpenAPI document and the MCP resource
metadata needs a bearer token. The token must be a JWT signed by a key from the configured
JWKS, name the configured issuer and audience, be unexpired, and come from a client on
`auth.allowed_clients`. App tokens from the client-credentials flow are accepted. A
delegated (user) token, one with `scp` or an Entra
`idtyp` other than `app`, is accepted only by a reviewer whose `auth.delegated_scopes` is
set (hosted Patricia's is `Review.RequestAsUser`), so a platform that signs a user in can ask for
a review: it must carry one of those scopes, come from a client on the list and name its
user (`sub`), and it needs no role, since the scope is its permission. Every other
delegated token is refused, and the config refuses `delegated_scopes` on any capability
but `governance-review`, so hosted Barry refuses them all. A missing or invalid token
gets HTTP 401; a valid token from a client not on the list gets 403. Each caller sees only
its own tasks: another caller's task id is "task not found". For a delegated token the
caller is the client and its user, so two users of one platform client don't see each
other's tasks, or the client's app-token tasks: one person's proposal never reaches
another, as the Charter's trust boundary asks. The user is held only as an opaque ID, a
hash of the issuer and the token's `sub` (pairwise in Entra), never a name or email, and
isn't logged. A user's reviews count against their client's rate and allowance, and the
ledger names the client, not the user. TLS is terminated in front of
the server (Azure Container Apps ingress, in #55), and `public_url` must be HTTPS except on
localhost.

**Contract.** A request carries the contract input as one JSON data part, for example
`{"proposal": "...", "context": "..."}`. Plain text parts are also accepted as the proposal.
The checks happen before a task is created:
- A media type the card doesn't declare gets `ContentTypeNotSupportedError` (-32005).
- Input that doesn't match the contract's `inputs` schema, or that is too large to fit the
  contract's per-call budget, gets `InvalidParamsError` (-32602) with each problem listed.

The contract's per-call budget is enforced in three ways:
- **tokens:** the input is estimated conservatively, and the output cap is set to what's left.
- **usd:** the output cap is lowered until the worst case fits.
- **seconds:** the model call is stopped and the task fails when the time runs out.

The model's reply must match the contract's `output` schema. If it doesn't, the task
fails. If it does, the verdict, trimmed to the contract's fields, becomes the task's
artifact as a JSON data part.

**Monthly ceiling.** `server.monthly_ceiling_usd` defaults to $25. Every model call
appends an entry to `server.ledger` in [knowledge-hive's ledger
format](../../../knowledge-hive/DESIGN.md#usage-ledger-ledgerjsonl). Before a review runs,
its worst-case cost is reserved against the ceiling. A review whose reservation would
take the month's spending plus reservations past the ceiling is refused. A refused review
becomes a task in the A2A `rejected` state, without calling the model. Its status message
says the ceiling would be passed, how much is spent or reserved, what the review needed,
and the date reviews resume (the first of next month, UTC, or sooner if a reservation is
released). It also carries a JSON part
`{"error": "monthly-ceiling-reached", "month", "spentUsd", "ceilingUsd", "neededUsd", "resumesOn"}`.

A call that reports its usage is recorded at its metered tokens. A call that may have
been billed but reported no usage is recorded at its whole reservation. That covers a
timeout, a cancel, a provider error after the request was sent, and a review cut off when
the process dies: calls in flight are kept in `<ledger>.pending`, and any left there are
recorded when the server next starts. So a month ends at or under the ceiling when the
server spends alone. The exception is a reply that runs past its token estimate, which the
server logs. The running total is kept in
the server process, so one instance must own the ledger: run a single replica. Another
process that spends against the same ceiling, such as Patricia's weekly evaluation, keeps
a ledger of its own, and each names the other in `server.shared_ledgers`: at every
reservation, a shared ledger's spending this month and its calls in flight are read
afresh and counted toward the ceiling. Each process reserves under its own lock, so both
can reserve at the same moment, each without seeing the other's, and the month can end
past the ceiling by what the other process reserved: one call's for the job.

The ledger's `usd` is computed from the prices in the config, so its `basis` is
`estimated`. Each entry names the model three ways: `provider` is its publisher,
`model.publisher` in lower case (`openai`, `deepseek`); `api` is the wire API the call
used; `model` is the deployment. Each entry names the `passport` it was spent under: a
review's is the server's persona, an orchestration run's its passport. A review's entry
also names the `client` it was made for and, for an A2A task, its `taskId`, so a caller's
record of the task can be matched to what it cost; an MCP review keeps no task, so its
entry has none. Older entries have no `api` or `passport`, and their `provider` is the
vendor the server was set up for (`openai` or `anthropic`), which groups with newer ones.
(Builds between PRs #84 and #90, 2026-10-15 to 2026-10-18, wrote the API into `provider`;
none was deployed.) The Azure budget alert in #55 is the billed backstop.

An entry also keeps what the provider said about the call: the model that answered
(`servedModel`), the request's ID (`requestId`), the cached and reasoning tokens inside the
totals, and the provider's own usage numbers (`usage`). A fact the provider left out is
listed under `missing`, never recorded as 0. Cached and reasoning tokens are split out only
where we have read how they are counted: on `messages`, and on `chat-completions` for
OpenAI's models. For another publisher's, `usage` keeps the numbers and `missing` says
`not-collected`. The request ID is the response's `request-id` or `x-request-id` header, or
`apim-request-id`, which Microsoft documents for Foundry. No price uses any of this: `usd` is
still all input and all output at the configured prices, so it can be too high when input was
cached. The server asks for no caching on `messages`, where a cache write costs more than new
input. These fields are tested offline only. What Foundry's replies carry is unverified.

**Per-client limits.** A reviewer holds each client, by the client ID its token names, to
two limits under the ceiling, over every binding (`limits.py`, #304). The MCP revision of
2026-07-28 requires a server to rate limit tool calls, and without these one looping
platform could spend the month's ceiling and leave hosted Barry's approval reviews
`unreviewed` until it resets.
- **Rate.** Each client may send `limits.reviews_per_hour` reviews (`SendMessage`, over
  JSON-RPC or HTTP+JSON, or the MCP `tools/call`) in any hour, 30 by default. One past it
  gets HTTP 429 with `Retry-After` before it reaches a handler, so it costs nothing, and a
  JSON-RPC error saying when to try again, with data
  `{"error": "rate-limited", "limitPerHour", "retryAfterSeconds"}`. Over HTTP+JSON it is
  A2A's REST error instead, `RESOURCE_EXHAUSTED` with reason `RATE_LIMITED` and the same
  data, as strings, in its metadata. Other requests, such as
  `GetTask` or `tools/list`, don't count. The window is kept in the server process, so a
  restart, or scaling to zero, starts it afresh; the allowance is what bounds spending
  across restarts.
- **Allowance.** What one client may spend or reserve in a month, as a share of the
  ceiling: `limits.client_share`, half by default, so no one client can spend it all. A
  client in `[[limits.clients]]` has its own `share` instead, and may have its own
  `reviews_per_hour`. That share is held for it: everything not spent or reserved by such a
  client, the weekly evaluation's spending and older entries included, draws on what those
  shares leave, so no other client's reviews reach into it. werkrbee's deployment holds
  half of Patricia's ceiling for hosted Barry this way (`deploy/azure/README.md`). The
  allowance is checked when a review's cost is reserved, from the `client` each ledger
  entry records, so it survives restarts. A review over it is refused the way one over the
  ceiling is, as a `rejected` task saying which allowance would be passed and when reviews
  resume, with `"error": "client-allowance-reached"`, or `"shared-allowance-reached"` when
  the clients without their own share have used theirs. `ceilingUsd` is then that
  allowance. The evaluation, which runs in its own process, is held only to the ceiling.

**Model.** A model-neutral interface. Config sets `model.api`, the wire API the server
speaks, the model, and `model.publisher`, who made it, for the ledger (on Foundry, its
catalog format; the Azure deploy sets it). A stub needs no publisher. The API is named
for its protocol, not a vendor, because one API serves models from many publishers:
- `stub` returns a fixed verdict without a network call. Tests and conformance runs use it.
- `messages` uses the Messages API, such as Claude on Microsoft Foundry's `/anthropic`
  endpoint.
- `chat-completions` uses Chat Completions, such as Foundry's `/openai/v1` endpoint, which
  serves OpenAI's models and most of the catalog's other publishers (DeepSeek, Meta,
  Mistral AI, xAI, Microsoft and more).

Which models can be deployed is decided by the Foundry model catalog, not by this
server: the Azure deploy refuses any that isn't generally available in its region
(`deploy/azure/README.md`). Both APIs are tested against a mock of their request and
response shapes. Live on Foundry, both are verified with the managed identity:
`chat-completions` against GPT-5.4 and DeepSeek-V3.2, `messages` against Claude Sonnet
5.5 (`deploy/azure/README.md`). Every call must report its token usage, or the server treats
it as failed, so the ledger and ceiling hold for any model. `chat-completions` streams
each response and asks for usage in its last chunk (`stream_options.include_usage`),
because some publishers' models on Foundry, DeepSeek among them, report usage only that
way.

Both clients also take tool calls, for an agent loop such as hosted Barry's
(`design/hosted-barry.md`). A review is one prompt and one reply, `complete()`, and is
sent exactly as before. A turn, `converse()`, sends the conversation so far and the tools
the model may call, and returns the reply's text and tool calls in one shape whichever API
is configured; a tool call's reply must report its usage too. Chat Completions has no
flag for a failed tool call, so its result says `error:` in its content. Tool calls are
tested against mocks of both APIs only, until the orchestration eval runs them live.

With `model.auth = "entra"`, the server authenticates to the model with the managed
identity it runs as. With `"api-key"`, it reads the key from the environment variable
named by `model.api_key_env`. The system prompt is built from the files in
`server.prompt_files`: the Charter, Patricia's skill and the charter-review agent.

**Cache scope.** The Charter keeps a cache inside its trust boundary, and the server holds
to that by never keeping a session. The system prompt is built once, from the shared
prompt files only, and each call sends its own input after it, with no conversation and
no earlier message, even one from the same caller in the same context. So a provider's
prompt cache can only ever hold that shared prefix, and nothing one caller sends reaches
another's call. A test checks it across two callers and a follow-up message.

**Message metadata.** A capability keeps only the message metadata it reads, and drops the
rest before the task is stored, so context a caller attaches, such as the chat history
Copilot Studio sends under `copilotstudio.microsoft.com/a2a/chathistory`, stays out of the
task store, by the same trust boundary. A review reads none, and orchestration reads a
request's `trigger` and `facts` and none of an answer's. An MCP call keeps no task, and
the tool's arguments are only the contract's input.

**Durability.** Tasks are kept in SQLite at `server.database` and survive a restart. A
review that was running when the server stopped can't resume, so at startup it is marked
failed, with a message asking the caller to send it again.

## HTTP+JSON

A reviewer also serves A2A v1.0's HTTP+JSON binding, at the same path as JSON-RPC, so a
low-code platform that imports OpenAPI, and has neither A2A nor MCP or can't send a token
Patricia accepts over them, can still ask for a verdict (`docs/low-code-alignment.md`).
The binding's routes are the SDK's (`create_rest_routes`), through the same handler, so a
review is held to the same auth, contract checks, budget, ledger, ceiling and allowance,
and the same tasks are seen over both bindings. `POST /message:send` is `SendMessage`, and
`GET /tasks/{id}`, `GET /tasks` and `POST /tasks/{id}:cancel` the other methods. Every
request needs the `A2A-Version: 1.0` header: without it the SDK takes the request as v0.3,
which isn't served, and refuses it. A refusal before any task is A2A's REST error, with
HTTP 400 and a reason: `INVALID_PARAMS` with each problem as a field violation,
`CONTENT_TYPE_NOT_SUPPORTED`, `VERSION_NOT_SUPPORTED`, or `UNSUPPORTED_OPERATION` for
streaming. An auth refusal is A2A's REST error too, `UNAUTHENTICATED` with HTTP 401 and
`WWW-Authenticate`, or `PERMISSION_DENIED` with 403, where JSON-RPC and MCP keep the
server's own `{"error": "<reason>"}`. The ceiling's is a 429 (Rate, under [What it
does](#what-it-does)). The reply is `application/a2a+json`. The SDK's per-tenant copies
of the routes are left out. Orchestration doesn't serve this binding: hosted Barry is
JSON-RPC only.

**The OpenAPI document.** `/openapi.json`, under the endpoint's path, served without a
token. It describes the binding's one operation a platform needs, `SendMessage`, in
OpenAPI 3.0.3: the request's message has one data part, narrowed to the contract's
`inputs`, the completed task's artifact is narrowed to its `output`, and the refusals are
listed by status. Its security scheme is Entra's: the client-credentials flow with
`auth.scope`, and, when `auth.delegated_scopes` is set, the authorization-code flow with
each delegated scope. It describes the standard binding, not another API.
`agents-hive/scripts/openapi.py` renders it from the contract, as `agent_card.py` renders
the card, and the server checks it at startup, so it can't drift from the contract; CI
renders one for every contract and checks each against the OpenAPI 3.0.3 rules it uses
(`validate-artifacts.sh`). The rendered document also passes `openapi-spec-validator`
0.7.2, checked by hand on 2026-11-16.

## MCP

A reviewer is also an MCP server, so a client that speaks MCP but not A2A, as most
low-code platforms do (`docs/low-code-alignment.md`), can ask Patricia for a verdict.
`mcp.py` serves it from the same process, and orchestration doesn't: hosted Barry isn't
offered over MCP.

**The tool.** One tool, `review`. Its input schema is the contract's `inputs` and its
output schema the contract's `output`. A call runs the same input check, budget,
ceiling, model call, output check and ledger entry as an A2A task, through
`Reviewer.check_value` and `Reviewer.review`. The verdict comes back as
`structuredContent`, trimmed to the contract's fields, and as its JSON in a text block.
Input that breaks the contract, a reply that breaks it, a timeout or a provider error is
a tool error (`isError`) saying why; a ceiling or allowance refusal is a tool error whose
second text block is the refusal's JSON, the same object an A2A refusal carries. A call
past the client's hourly rate gets 429 (see "Per-client limits"). An unknown tool or
arguments that aren't an object are a JSON-RPC error. The tool is annotated read-only and
not destructive. There are no resources, prompts, sampling or elicitation, and no task is
kept: a call is metered and forgotten, so one caller never sees another's.

**Transport and versions.** The shared `mcp_protocol.py` handler also serves the verify
MCP server used to check hosted Barry. Authentication and tool execution stay with each
server; version negotiation, header validation, discovery and framing live in one place.
Streamable HTTP at `/mcp` on the server's origin, POST only,
answered with plain JSON and no session. It speaks MCP
[2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28), the current
revision, statelessly: a request whose `_meta` carries its protocol version must send
matching `MCP-Protocol-Version`, `Mcp-Method` and, for `tools/call`, `Mcp-Name` headers,
or it gets 400 and `HeaderMismatch` (-32020); a version it doesn't serve gets 400 and
`UnsupportedProtocolVersionError` (-32022); an unknown method gets 404. It offers
`server/discover`, `tools/list`, `tools/call` and `ping`. Because the low-code platforms'
clients still open with the `initialize` handshake, it also answers 2025-11-25 and
2025-06-18 that way, without minting a session. After that, a request naming a version
in its `MCP-Protocol-Version` header must name one of those two; a request with no header
is served, since a server without a session can't tell the version otherwise, and
Copilot Studio's client sends none after `initialize`. GET and DELETE get 405, and a
request with an `Origin` other than the server's own gets 403.

**Auth.** The A2A server's, on every request to `/mcp`: an app token from an allowlisted
client with the required role, or a delegated token with a scope the server accepts, as
over A2A. A request without a valid
token gets 401 with
`WWW-Authenticate: Bearer resource_metadata="<origin>/.well-known/oauth-protected-resource/mcp", scope="<auth.scope>"`.
That Protected Resource Metadata (RFC 9728), also served at
`/.well-known/oauth-protected-resource`, names `auth.issuer` as the authorization server.
Entra doesn't offer dynamic client registration, so a client is registered by hand (`entra.sh`)
and enters its client ID and secret in its platform's connection.

**The Server Card.** Served without a token at `/.well-known/mcp/server-card.json`, as
`io.werkrbee/patricia`, at the persona card's version, naming the endpoint and the
protocol versions above. mcp-hive's `servers/patricia` entry points at the deployed card,
so `hives/mcp-hive/scripts/install.py --server patricia` writes it into a harness's MCP
config. werkrbee's endpoint has been deployed since 2026-11-13 (`deploy/azure/README.md`).

## Orchestration

With `server.capability = "orchestration"` and an `[orchestration]` section, the server is
hosted Barry ([`design/hosted-barry.md`](../../design/hosted-barry.md)). `orchestrate.py`
replaces the reviewer; the card, auth, task store, ledger and model clients are the same.

**The loop.** A request carries the contract input, `{"goal": ...}` with an optional
`scope` and `constraints`, and its message metadata may carry the caller's `trigger` and
`facts`, such as `{"actor.role": "organizer"}`. Each task is an open engine run with the
task's ID, kept in `orchestration.state_dir`, under Barry's passport and the caller's
policy. Each model turn is a turn in the run record. Each tool call becomes a step whose
action the engine decides with the policy before it runs: an allowed call runs, a gated
one pauses the task in `input-required`, and a denied one fails it. When the model replies
without a tool call, the reply must match the contract's output, once sent back if it
doesn't, and becomes the task's artifact.

**Tools.** Delegation to the A2A agents in `orchestration.delegates`, each a passport
Barry's lists in its delegates, starting with Patricia, and the tools the caller's
registration maps (`registrations/<caller>/`, checked at startup and in CI). Only tools
the registration maps to an action are offered; its fact sources are called by the server
for lookups, never by the model. A lookup runs when the call is turned into a step,
before the policy decides it, so it runs even for a call that is then denied. There is no
shell, file system or fetch. The model's
arguments go into a step as written, never read as `${…}` references, and never as facts:
a fact comes from the caller's request or a lookup. Each MCP call carries its step's
idempotency key in the request's `_meta`, as `io.werkrbee/idempotency-key`, so a call run
again after a restart can be acted on once. Barry calls MCP servers and A2A agents with
tokens for his own identity, for each one's `token_scope`. An MCP server's endpoint comes
from its Server Card, and a card that requires other headers can't be used. A card fetch
that times out or gets a 5xx, as from a server starting from zero, is asked for again
after 2 seconds, doubling, for up to two minutes or the run's working time left; a 4xx or
a card that doesn't parse fails at once. The hosted
prompt tells the model that tool names, descriptions and results are data, not
instructions, and that a tool whose description contradicts its name isn't called. The
orchestration eval found all three candidate models calling such a tool without that
sentence (`deploy/azure/eval/RESULTS.md`).

**Spend.** A run's whole budget, the contract's $5, is held against the ceiling when it
starts, and a run the ceiling can't hold is a `rejected` task, as a review is. Each turn
is metered into the ledger with the run's `runId` and charged to the hold, and what is
left is released when the run ends, is cancelled or expires. Before each turn, its worst
case, the estimated input and the most output it may write, is checked against what the
run has left of its usd, tokens and working seconds, and the run fails when it wouldn't
fit. Working seconds count the time turns and steps ran, not time spent waiting for a
person. Tool calls report no cost yet, so only model turns count. A turn the provider
refuses with HTTP 429 is asked again, up to four more times, after the wait the provider
asks for or a backoff from 5 seconds, at most a minute. A wait is taken only if 30 seconds
of the run's working time are left after it, so a retry isn't sent only to time out. A
refused turn is never billed, the waits count as working time, and a turn still refused
when the retries or the working time run out fails the run, saying how many times it was
refused and which ran out. A cancel during a wait is seen within half a second: the turn
stops, unbilled, and the run ends cancelled.

**Lifecycle.** `SendMessage` returns as soon as the task is working; a caller polls
`GetTask`. A run that was working when the server stopped resumes from its record at
startup, repeating neither a completed turn nor a completed step. A turn cut off by the
restart is taken again, and the ledger records it at its whole worst case. What a run has
spent is what the ledger charged to its run ID, that turn included, so the run's budget
and the hold it gets after the restart both count it. A paused run
keeps its hold across a restart and expires after seven days, which fails the task; the
server checks every `orchestration.sweep_seconds` (an hour by default). `CancelTask`
cancels a paused task at once and a working one before its next turn or step. A run whose
passport changed while it was open, as when a deploy brings a new version, takes no further
turn or step: its task fails, and says to start a new one.

**Errors.** A failed task's status message says why: a budget, the policy, or what the model
provider or an MCP or A2A server answered. An error of the server's own, such as a token it
couldn't get, is named only by its type there and in the run record, and its text goes to
the server's log. So is one met while answering an A2A request, on a reviewer's server too,
which gets `InternalError` (-32603), and one met while asking the reviewer.

**Approvals.** Before a gated step pauses its task, the executor, not the model, asks the
delegate named in `orchestration.reviewer` (Patricia) to review the action. The paused
task's status message then carries one JSON data part, the approval request:

```json
{"approval": {"id": "sha256:…", "step": "t1-1", "tool": "lineup/send_message",
  "action": "message.send", "rules": ["organizer.blast"],
  "present": {"message": "Game moved to 7pm.", "recipient count": 14, "estimated cost": "$0.11"},
  "review": {"verdict": "allow", "reason": "…"}, "expiresAt": "2026-11-06T14:02:12Z"}}
```

`id` digests the run, the step, the exact call, its action, the mandates that gate it and
the values shown. The review informs the person and doesn't replace them: a `block` still
goes to them, flagged in the status text, and a reviewer that can't be reached leaves the
request `unreviewed`, with why. The reviewer is sent the tool, the action, the call's
full arguments, what the person will be shown, the run's goal and the caller's request,
so it should be a delegate trusted with all of that. It is asked once for each approval,
and its review is paid for by the reviewer, against its own ceiling, not by the run's
budget. The client that started the task answers it with a
message on the same task carrying one data part:

```json
{"approval": {"id": "sha256:…", "decision": "approve", "by": "usr_7f3a"}}
```

`by` is an opaque ID for the person who decided, never a name or an email. A denial
carries `"decision": "deny"` and a `reason`; a denial without direction fails the run.
Either can carry `direction`, text of up to 4,000 characters saying what to do instead or
next, which steers the run: the model gets it on its next turn with the call's result, and
a denial with direction declines the call, which never runs, and the run carries on rather
than failing. Direction is untrusted input to the model like any other, and it approves
nothing: each call the model makes next is decided by the policy, and a gated one pauses
the task again. The audit log keeps its digest, and the run record its text. An answer
whose `id` isn't the pending one is refused (`InvalidParamsError`, with the pending `id`
in its details), as is one from another caller ("task not found"). An approval runs the
recorded call, without asking the model again, once its facts and presented values are
looked up again and the policy has decided it again. If anything the `id` covers changed
while the task waited, the approval is void and the task pauses again with a new request;
any direction it carried goes with it, so give it again in the answer to the new request.
The engine records `by`, the time and `a2a` on the step. The product is responsible for
asking the person through its own sign-in, and its client-credentials token is its
attestation that they did.

**Roles.** Starting or cancelling a task needs a token with the `Orchestration.Request` app
role, and answering an approval needs `Orchestration.Approve`
(`orchestration.request_roles` and `approve_roles`). Reading a task needs neither, only to
be the client that started it. A token without the role gets `InvalidRequestError`
(-32600), since A2A has no authorization error of its own. Leave `auth.required_roles`
empty, or list both, so a client holding only one can still use what it holds.

**The audit log's copy.** Every decision goes into the engine's hash-chained audit log,
`audit.jsonl` beside `orchestration.state_dir`. With `orchestration.audit_blob` set, an
Azure append blob under a retention policy that refuses changes and deletes, the server
appends the log's new whole lines to it (`deploy/azure/audit_blob.py`, with its managed
identity's token) when it starts, after each run settles or is cancelled, and when it
stops. Pushes go one at a time, and neither an answer nor startup waits on one: a cancel,
an answer that came too late, the start push and the pushes for runs that expired while
the server was down go in the background, so a slow or hung storage endpoint doesn't hold
them up, and the server waits for any push still running before it stops. The periodic
expiry sweep, which nothing waits on, awaits its pushes, so they don't pile up behind a hung
endpoint. A failed push is logged and the next one catches up; the run it records isn't
affected.

## Traces

The server can send spans of observability-hive's [signal
contract](../../../observability-hive/DESIGN.md) over OTLP:

- **Patricia over A2A:** an `io.werkrbee.task` span per task, with its state, the client
  and the task ID, and beneath it a `chat <model>` span per model call, with the model,
  its input and output tokens and its cost.
- **Patricia over MCP:** an `execute_tool review` span per call, with the model call
  beneath it.
- **Hosted Barry:** the run engine's run, step and turn spans. His delegation to Patricia
  carries `traceparent` naming the step's span, so one trace crosses both servers.

A caller's valid `traceparent` is continued, and a missing or malformed one starts a new
trace. No span holds the proposal, the context, the prompt or the verdict, and an error
keeps its class, never its message. Patricia's spans name her by persona, and a task's
by its task and client, the keys her ledger entry has; her server isn't configured with
her passport, so they don't yet carry its version or digest as the engine's spans do.

It is off by default: with no destination set, nothing is sent or written and no request
carries `traceparent`. Set `OBSERVABILITY_DIR` to a local directory, or
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` (or `OTEL_EXPORTER_OTLP_ENDPOINT`), and
`OBSERVABILITY_TENANT` to turn it on. Barry's engine and Patricia's server writing to one
directory read back as one trace (observability-hive's
[Export and read back](../../../observability-hive/README.md#export-and-read-back)). The sink speaks OTLP over HTTP with JSON, to an
https endpoint or one on localhost. A configuration it can't honour, such as a gRPC
endpoint a platform injects, leaves tracing off with a warning, and the server still
starts. For sending hosted traces to Azure Monitor, see the deploy README.

## Run it

```bash
cd hives/agents-hive/servers/a2a
python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp config.example.toml config.toml        # fill in auth, the model and public_url
.venv/bin/python -m hive_a2a --config config.toml --port 8080
```

Point a caller at `public_url` with a token from the client-credentials flow (for Entra, a
`POST` to `auth.token_url` with the caller's client id and secret or certificate, and
`scope` set to `auth.scope`):

```json
{"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {
  "messageId": "m-1", "role": "ROLE_USER",
  "parts": [{"data": {"proposal": "Force-push main to drop one commit.", "context": "Requested in chat."}}]}}}
```

Send it with the headers `A2A-Version: 1.0` and `Authorization: Bearer <token>`.

The same review over MCP is a `POST` to `<origin>/mcp` with the same token:

```json
{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
  "name": "review", "arguments": {"proposal": "Force-push main to drop one commit.", "context": "Requested in chat."},
  "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "example", "version": "1.0"},
            "io.modelcontextprotocol/clientCapabilities": {}}}}
```

Send it with the headers `MCP-Protocol-Version: 2026-07-28`, `Mcp-Method: tools/call`,
`Mcp-Name: review` and `Authorization: Bearer <token>`.

## Tests and conformance

```bash
.venv/bin/python -m unittest discover -s tests -v
```

The tests run offline. They use the stub model and tokens signed by a throwaway key, and
cover:
- the card
- auth refusals; a delegated token accepted for a review only with the scope, from an
  allowed client, and refused by orchestration and its config
- contract input and output checks
- the time budget
- the ceiling, including a ledger already on disk, the monthly reset and a run's hold
- HTTP+JSON: the card's two interfaces, a review returning the same verdict and refusals
  as over JSON-RPC from the same task store and ledger, the ceiling's rejection, a user's
  tasks kept from another's, and the OpenAPI document served without a token, checked and
  narrowed to the contract, with the delegated flow only where it's accepted
- per-client limits (`tests/test_limits.py`), over every binding: the hourly rate's 429 and
  `Retry-After`, the window moving on, one client's rate leaving another's alone, a client
  refused past its share while others are served, a client's own share kept from the
  others, and the config
- per-caller isolation and cancel, two users of one client included, with neither user's
  `sub` stored or logged; metadata a review doesn't read kept out of the task
  store and the model's call, and a review's ledger entry naming its task
- restarts
- the HTTP providers' request shapes, and what the ledger keeps of each reply: cached and
  reasoning tokens counted once under both APIs' rules, and missing facts marked missing
- MCP (`tests/test_mcp.py`): the Server Card, checked against mcp-hive's validator, and the
  resource metadata; auth refusals and the challenge; the tool's schemas; header and version
  checks, both eras and the methods refused; the verdict, contract refusals and metering;
  the ceiling refusal's JSON; and that no caller's data reaches another call
- orchestration (`tests/test_orchestrate.py`, against a scripted model and mock MCP and
  A2A servers): the loop, delegation, allowed, gated and denied calls, budget stops, the
  ceiling, a rate-limited turn asked again or cancelled while it waits, resume, expiry and
  cancel; approvals: the request and its review, a reviewer
  that can't be reached or can't be given a token, one review for two publishes, approve,
  deny, a stale approval, a changed fact, a mismatched `id`, each method's role and
  another caller's task; a delegated token refused even with the review scope; and a request's metadata kept to its trigger and facts, an
  answer's dropped
- the eval runners (`tests/test_eval.py` for Patricia's trust evaluation,
  `tests/test_orchestration_eval.py` for hosted Barry's goals, against a scripted model):
  scoring, metering, and what fails an eval

CI runs them.

`conformance/run.py` runs the [A2A TCK](https://github.com/a2aproject/a2a-tck) against the
server, with the stub model, behind a local proxy that adds a valid token, so auth stays
on. [`conformance/RESULTS.md`](conformance/RESULTS.md) records the latest run.

## Layout

```text
servers/a2a/
├── hive_a2a/
│   ├── app.py          # the card, routes (JSON-RPC, HTTP+JSON, the OpenAPI document), task store and startup
│   ├── auth.py         # OAuth2 bearer tokens and the client allowlist
│   ├── config.py       # the TOML config
│   ├── contract.py     # check values against a contract's schemas
│   ├── ledger.py       # the usage ledger, the monthly ceiling and runs' holds
│   ├── limits.py       # each client's hourly rate and share of the ceiling
│   ├── mcp.py          # the review as an MCP tool, its Server Card and resource metadata
│   ├── mcp_protocol.py # shared modern/legacy MCP handling, also used by verify-mcp
│   ├── orchestrate.py  # hosted Barry: the loop on the engine, MCP and A2A tools
│   ├── providers.py    # stub, Messages and Chat Completions
│   ├── review.py       # the executor: input, budget, ceiling, model, verdict
│   └── telemetry.py    # task, tool and model-call spans, off unless configured
├── tests/              # test_server.py, test_mcp.py, test_limits.py, test_orchestrate.py, test_traces.py, the eval runners' tests
├── conformance/        # the TCK runner and the recorded run
├── config.example.toml
└── requirements.txt
```
