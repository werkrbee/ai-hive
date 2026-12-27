"""Model providers behind one interface: given a system prompt, a user prompt and an
output-token cap, return text and the tokens the provider metered. Each is named for the
wire API it speaks, not for a vendor, since one API serves models from many publishers:

  stub              no network; a fixed verdict, for tests and conformance runs
  messages          the Messages API, e.g. Claude on Microsoft Foundry's /anthropic endpoint
  chat-completions  the Chat Completions API, e.g. Microsoft Foundry's OpenAI v1 endpoint,
                    which serves OpenAI's models and the catalog's other publishers'

complete() is one prompt and one reply, as a review is. converse() is a turn of an agent
loop: it sends the conversation so far and the tools the model may call, and returns the
reply's text and tool calls in the same shape whichever API is configured. The
conversation is a list of turns: a User prompt, a Completion the model returned, or a
list of the Results of the tool calls that Completion made. Every reply must report its usage, a tool call's as well, or
it is refused, so the ledger can meter each turn. A reply also carries what else the
provider said about the call, for the ledger: the model that answered, the request's ID, the
cached and reasoning tokens inside its totals, and its own usage numbers. What it didn't say
is listed as missing, never taken to be zero (docs/ai-spend/accounting.md).

Which one, which model and where it is served are configuration. With model.auth =
"entra" the provider authenticates with a Microsoft Entra token from the environment's
managed identity; otherwise with an API key read from the named environment variable.

Both are tested against a mock of their API's request and response shapes. Live on
Foundry, both are verified with the managed identity (deploy/azure/README.md).
"""
import json
import math
import os
import re
from dataclasses import dataclass, field, replace

import httpx

ENTRA_SCOPE = "https://cognitiveservices.azure.com/.default"


class ProviderError(Exception):
    def __init__(self, message, completion=None, sent=True, status=None, retry_after=None):
        super().__init__(message)
        self.completion = completion
        self.sent = sent  # False when the request never left, so nothing can have been billed
        self.status = status  # the HTTP status, when the provider answered with one
        self.retry_after = retry_after  # seconds the provider asked to wait (Retry-After), if any


def _http_error(name, r):
    try:
        wait = float(r.headers.get("retry-after", ""))
    except ValueError:
        wait = None
    return ProviderError(f"{name} returned HTTP {r.status_code}", status=r.status_code,
                         retry_after=wait if wait is not None and wait >= 0 else None)


@dataclass(frozen=True)
class Tool:
    """A tool the model may call: parameters is a JSON Schema object for its arguments."""
    name: str
    description: str
    parameters: dict


@dataclass(frozen=True)
class ToolCall:
    id: str  # the provider's id for the call, which its result must name
    name: str
    arguments: dict


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int  # all of it, text read from or written to a cache included
    output_tokens: int  # all of it, reasoning included
    cut_off: bool = False  # the reply stopped at its output-token limit
    tool_calls: tuple = ()  # ToolCalls, in the order the model made them
    # What else the provider said about the call, under the ledger's names, and why each fact
    # it lacks is missing. Empty for the stub, which calls no provider.
    facts: dict = field(default_factory=dict)  # servedModel, requestId, cacheRead, cacheWrite, reasoning
    missing: dict = field(default_factory=dict)  # one of those names -> not-exposed or not-collected
    usage: dict = field(default_factory=dict)  # the provider's own usage numbers


@dataclass(frozen=True)
class User:
    """A prompt in a conversation."""
    text: str


@dataclass(frozen=True)
class Result:
    """What a tool call returned, or the error it failed with."""
    call_id: str
    content: str
    error: bool = False


def _calls_error(name, completion):
    return ProviderError(f"{name} response has a tool call without an id, a name or object arguments",
                         completion)


class Stub:
    """Returns a fixed verdict without calling a model. Counts about four characters a token."""

    def __init__(self, model):
        self.name, self.model = "stub", model.name

    async def complete(self, system, user, max_tokens):
        text = json.dumps({
            "verdict": "allow-with-conditions",
            "reason": "Stub provider: no model reviewed this proposal.",
            "conditions": ["Configure a real model provider before relying on this verdict."],
        })
        return Completion(text, (len(system) + len(user)) // 4 + 1, len(text) // 4 + 1)

    async def converse(self, system, history, tools, max_tokens):
        """Never calls a tool: the same fixed reply, counted over the whole conversation."""
        user = "".join(t.text if isinstance(t, (User, Completion)) else "".join(r.content for r in t)
                       for t in history)
        return await self.complete(system, user, max_tokens)

    async def aclose(self):
        pass


class _HTTP:
    def __init__(self, model, transport=None):
        self.model = model.name
        self.publisher = model.publisher.lower()
        self.base_url = model.base_url.rstrip("/")
        self.auth = model.auth
        self.api_key_env = model.api_key_env
        self.client = httpx.AsyncClient(transport=transport, timeout=None)
        self.credential = None

    async def _token(self):
        if self.auth == "entra":
            if self.credential is None:
                from azure.identity.aio import DefaultAzureCredential
                self.credential = DefaultAzureCredential()
            return (await self.credential.get_token(ENTRA_SCOPE)).token
        key = os.environ.get(self.api_key_env or "")
        if not key:
            raise ProviderError(f"the environment variable {self.api_key_env} holds no API key", sent=False)
        return key

    async def _post(self, path, headers, body):
        """The reply's JSON and its headers."""
        try:
            r = await self.client.post(self.base_url + path, headers=headers, json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name} request failed: {type(e).__name__}")
        if r.status_code != 200:
            raise _http_error(self.name, r)
        try:
            return r.json(), r.headers
        except ValueError:
            raise ProviderError(f"{self.name} returned a body that isn't JSON")

    async def aclose(self):
        await self.client.aclose()
        if self.credential is not None:
            await self.credential.close()


def _count(value):
    """value when it is a token count, else None. A number past 2**53, which JSON's readers
    can't all keep whole, is no count."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2 ** 53 else None


# What a model name or a request ID may look like. Both come from outside and go into the
# ledger, which must never hold a reply's text, so anything else is left out.
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:/@-]{1,128}")
USAGE_NAME = re.compile(r"[a-z0-9_]{1,64}")


def _numbers(usage, nested=True):
    """A usage object's numbers as the provider gave them, one level of breakdown included.
    Text and lists are left out, and so is a number too big to be a float."""
    kept = {}
    for name, value in usage.items():
        if not USAGE_NAME.fullmatch(name):
            continue
        if isinstance(value, dict) and nested:
            inner = _numbers(value, nested=False)
            if inner:
                kept[name] = inner
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                finite = math.isfinite(value)
            except OverflowError:
                finite = False
            if finite:
                kept[name] = value
    return kept


def _part(usage, group, name):
    """usage[group][name], or None when the provider sent no such breakdown."""
    return usage[group].get(name) if isinstance(usage.get(group), dict) else None


def _said(model, request_id, usage, i, o, parts, known=True):
    """A Completion's facts, missing and usage. parts are the cacheRead, cacheWrite and
    reasoning counts as the provider gave them, None where it gave none. A fact it didn't give
    is not-exposed. One it gave that can't be used is not-collected: a malformed value, parts
    larger than the total they belong to, or, when known is False, a count that no document we
    have read says is inside that total."""
    facts, missing = {}, {}
    for name, value in (("servedModel", model), ("requestId", request_id)):
        if value is None or value == "":
            missing[name] = "not-exposed"
        elif isinstance(value, str) and IDENTIFIER.fullmatch(value):
            facts[name] = value
        else:
            missing[name] = "not-collected"
    counts = {name: _count(value) for name, value in parts.items()}
    fits = {"reasoning": (counts["reasoning"] or 0) <= o}
    fits["cacheRead"] = fits["cacheWrite"] = (counts["cacheRead"] or 0) + (counts["cacheWrite"] or 0) <= i
    for name, value in parts.items():
        if value is None:
            missing[name] = "not-exposed"
        elif known and counts[name] is not None and fits[name]:
            facts[name] = counts[name]
        else:
            missing[name] = "not-collected"
    return {"facts": facts, "missing": missing, "usage": _numbers(usage)}


def _request_id(headers, name):
    """The API's own request ID header, or the one Microsoft Foundry documents."""
    return headers.get(name) or headers.get("apim-request-id")


def _messages_turn(turn):
    """A conversation's turn as the Messages API takes it."""
    if isinstance(turn, User):
        return {"role": "user", "content": turn.text}
    if isinstance(turn, Completion):
        content = [{"type": "text", "text": turn.text}] if turn.text else []
        content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in turn.tool_calls]
        return {"role": "assistant", "content": content}
    return {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, **({"is_error": True} if r.error else {})}
        for r in turn]}


class Messages(_HTTP):
    name = "messages"

    async def complete(self, system, user, max_tokens):
        return await self.converse(system, [User(user)], (), max_tokens)

    async def converse(self, system, history, tools, max_tokens):
        token = await self._token()
        headers = {"anthropic-version": "2023-06-01"}
        if self.auth == "entra":
            headers["authorization"] = f"Bearer {token}"
        else:
            headers["x-api-key"] = token
        body = {"model": self.model, "max_tokens": max_tokens, "system": system,
                "messages": [_messages_turn(t) for t in history]}
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                             for t in tools]
        data, answered = await self._post("/v1/messages", headers, body)
        usage = data.get("usage") or {}
        i, o = _count(usage.get("input_tokens")), _count(usage.get("output_tokens"))
        if i is None or o is None:
            raise ProviderError("messages response has no token usage")
        # This API reports cached text beside its input count, so the whole input is all three.
        read, written = usage.get("cache_read_input_tokens"), usage.get("cache_creation_input_tokens")
        i += (_count(read) or 0) + (_count(written) or 0)
        said = _said(data.get("model"), _request_id(answered, "request-id"), usage, i, o, {
            "cacheRead": read, "cacheWrite": written,
            "reasoning": _part(usage, "output_tokens_details", "thinking_tokens")})
        blocks = [b for b in data.get("content") or [] if isinstance(b, dict)]
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        reply = Completion(text, i, o, cut_off=data.get("stop_reason") == "max_tokens", **said)
        calls = []
        for b in blocks:
            if b.get("type") != "tool_use":
                continue
            if not (isinstance(b.get("id"), str) and b["id"] and isinstance(b.get("name"), str) and b["name"]
                    and isinstance(b.get("input"), dict)):
                raise _calls_error(self.name, reply)
            calls.append(ToolCall(b["id"], b["name"], b["input"]))
        return replace(reply, tool_calls=tuple(calls))


class ChatCompletions(_HTTP):
    """Streams the response and asks for usage in its last chunk. Some of the catalog's
    publishers, DeepSeek among them, leave usage null on Foundry's OpenAI v1 endpoint unless
    the response is streamed with stream_options.include_usage, and the server can't price a
    call without it."""

    name = "chat-completions"

    async def complete(self, system, user, max_tokens):
        """A review's reply is one JSON object, so it asks for JSON mode; a turn doesn't."""
        return await self._converse(system, [User(user)], (), max_tokens, {"type": "json_object"})

    async def converse(self, system, history, tools, max_tokens):
        return await self._converse(system, history, tools, max_tokens, None)

    async def _converse(self, system, history, tools, max_tokens, response_format):
        token = await self._token()
        body = {"model": self.model, "max_completion_tokens": max_tokens}
        if response_format:
            body["response_format"] = response_format
        body |= {"stream": True, "stream_options": {"include_usage": True},
                 "messages": [{"role": "system", "content": system}] + [m for t in history for m in _chat_turn(t)]}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                               "parameters": t.parameters}} for t in tools]
        text, usage, finish, pending, served, request_id = await self._stream(
            "/chat/completions", {"authorization": f"Bearer {token}"}, body)
        i, o = _count(usage.get("prompt_tokens")), _count(usage.get("completion_tokens"))
        if i is None or o is None:
            raise ProviderError("chat-completions response has no token usage")
        # OpenAI documents its cached and reasoning tokens as inside its two totals. Other
        # publishers' models answer through this API too, and we have read no such rule for them.
        said = _said(served, request_id, usage, i, o, {
            "cacheRead": _part(usage, "prompt_tokens_details", "cached_tokens"),
            "cacheWrite": _part(usage, "prompt_tokens_details", "cache_write_tokens"),
            "reasoning": _part(usage, "completion_tokens_details", "reasoning_tokens")},
            known=self.publisher == "openai")
        reply = Completion(text, i, o, cut_off=finish == "length", **said)
        calls = []
        for _, c in sorted(pending.items()):
            try:
                arguments = json.loads(c["arguments"] or "{}")
            except ValueError:
                arguments = None
            if not (c["id"] and c["name"] and isinstance(arguments, dict)):
                raise _calls_error(self.name, reply)
            calls.append(ToolCall(c["id"], c["name"], arguments))
        if not text and not calls:
            raise ProviderError("chat-completions response has no message", reply)
        return replace(reply, tool_calls=tuple(calls))

    async def _stream(self, path, headers, body):
        """Reads the server-sent events: the text of each chunk's first choice, in order, the
        last usage any chunk carried, the first choice's finish reason, its tool calls, each
        assembled from its fragments by index, the model the chunks name, and the request's ID."""
        parts, usage, finish, calls, served, request_id = [], {}, None, {}, None, None
        try:
            async with self.client.stream("POST", self.base_url + path, headers=headers, json=body) as r:
                if r.status_code != 200:
                    raise _http_error(self.name, r)
                request_id = _request_id(r.headers, "x-request-id")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        raise ProviderError(f"{self.name} streamed an event that isn't JSON")
                    if not isinstance(chunk, dict) or "error" in chunk:
                        raise ProviderError(f"{self.name} streamed an error")
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    served = chunk.get("model") or served  # Azure's first chunk names none
                    choices = chunk.get("choices")
                    first = choices[0] if isinstance(choices, list) and choices else {}  # Azure's first chunk has none
                    delta = first.get("delta") if isinstance(first, dict) else None
                    if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                        parts.append(delta["content"])
                    for d in (delta.get("tool_calls") if isinstance(delta, dict) else None) or []:
                        if not isinstance(d, dict) or not isinstance(d.get("index"), int):
                            raise ProviderError(f"{self.name} streamed a tool call without an index")
                        c = calls.setdefault(d["index"], {"id": "", "name": "", "arguments": ""})
                        f = d.get("function") if isinstance(d.get("function"), dict) else {}
                        c["id"] = c["id"] or (d.get("id") if isinstance(d.get("id"), str) else "")
                        c["name"] += f.get("name") if isinstance(f.get("name"), str) else ""
                        c["arguments"] += f.get("arguments") if isinstance(f.get("arguments"), str) else ""
                    if isinstance(first, dict) and isinstance(first.get("finish_reason"), str):
                        finish = first["finish_reason"]
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name} request failed: {type(e).__name__}")
        return "".join(parts), usage, finish, calls, served, request_id


def _chat_turn(turn):
    """A conversation's turn as Chat Completions messages. A tool message has no error flag,
    so a failed call's result says so in its content."""
    if isinstance(turn, User):
        return [{"role": "user", "content": turn.text}]
    if isinstance(turn, Completion):
        m = {"role": "assistant", "content": turn.text or None}
        if turn.tool_calls:
            m["tool_calls"] = [{"id": c.id, "type": "function",
                                "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                               for c in turn.tool_calls]
        return [m]
    return [{"role": "tool", "tool_call_id": r.call_id, "content": f"error: {r.content}" if r.error else r.content}
            for r in turn]


def create(model, transport=None):
    if model.api == "stub":
        return Stub(model)
    return {"messages": Messages, "chat-completions": ChatCompletions}[model.api](model, transport)
