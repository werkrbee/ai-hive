# What each harness can tell us about use and cost

Status: draft (#382). The owner has settled the points marked *Decided*; the rest are open. It
extends the [harness matrix](../harness-matrix.md), which has prices and setup. This page asks a
different question: once work is done, what can the product actually report? Vendor documents were
read on 2026-12-25. Nothing was connected, bought or tested for this page.

## In short

- **Coding tools are the best covered.** Eight of the ten have a recorded run in which we saw
  input, cached and output tokens. Devin Desktop and Kiro have none. Kiro counts credits. Devin
  reports compute units, and only to Enterprise customers.
- **Business platforms mostly report their own units**: credits, actions, assists, agent hours.
  Workato, Agentforce, UiPath and Dify also document token counts.
- **The model that really answered is rarely proven.** GitHub Copilot, Workato and Copilot Studio
  document it. Most others report a model *name*, which may only be the one asked for.
- **Nobody reports why the work was done.** No product we read says what a request was *for*. That
  has to come from the person or program asking.
- **No harness gives an invoice.** Most give an estimate, a credit count or nothing. Real charges
  come from the biller's own reports.
- **The House's own agents now keep facts they used to drop**: the served model, cached and
  reasoning tokens and the provider's request ID. This is tested offline, not on a live reply.

## How to read the tables

| Mark | Meaning |
|---|---|
| **Seen** | In a run the House recorded, on the version shown. Not re-tested here |
| **Says so** | The maker's document says it is available. We haven't tried it |
| **Name only** | A model name is given, but not whether it is the one asked for or the one that answered. Example: a log says "Sonnet", and so did the menu |
| **No** | The document lists what is reported and this isn't in it, or the run showed it isn't given |
| **?** | We found no answer. It doesn't mean no |

## Coding tools

| Harness, version in our run | Model that answered | Input, cached, output | Reasoning count | Effort | Link to one request | Time, outcome | Cost |
|---|---|---|---|---|---|---|---|
| Claude Code 2.1.322 | Name only | Seen | ? | Says so | Says so | Says so | Seen: own estimate |
| GitHub Copilot 1.0.108 | Says so | Seen | Says so | ? | Says so | Says so | Seen: AI credits |
| Codex 0.167.0 | Name only | Seen | Says so | Says so, as set | By conversation | Says so | No |
| Grok Build 2026.11.10 | No: the one asked for | Seen | No | ? | Says so | Outcome says so; time only for Grok Bot | Says so: admin report |
| Gemini CLI, Antigravity 1.5.5 | Name only | Seen (Antigravity) | Says so (Gemini CLI) | ? | By prompt (Gemini CLI) | Says so (Gemini CLI) | No |
| Devin Desktop, no run | ? | ? | ? | ? | By session, Enterprise only | ? | Enterprise only: compute units a day |
| Kiro, no run | Name only, can be "auto" | No | No | ? | Says so | Says so | Says so: credits |
| Cline 3.0.74 | Name only | Seen | ? | ? | By task | Says so | Says so |
| OpenCode 2.2.7 | Name only | Seen | Seen | ? | By session | ? | Says so: session total |
| Goose 1.59.0 | Name only | Seen | ? | ? | By session | ? | Seen: own estimate |

None of them reports the purpose of the work.

**Where it comes from, who can get it, how fresh it is, and what to watch for**

- **Claude Code.** From its JSON output, or telemetry you switch on and send to your own
  collector, about as it happens. Input *excludes* cached text. Effort is what was applied to the
  request, in its token and cost figures and its request events. Its dollars are worked out on the
  user's machine at list price or your configured rates, and its maker calls them approximations.
  On a subscription they aren't your bill. Email is included when known.
  [Monitoring](https://code.claude.com/docs/en/monitoring-usage),
  [costs](https://code.claude.com/docs/en/costs)
- **GitHub Copilot.** From telemetry you switch on; billing reports need an organization
  administrator. It separates the model asked for from the one that replied. One field called
  `cost` is a billing multiplier and *not money*; credits are in another. VS Code's local agent
  has different fields.
  [Telemetry](https://docs.github.com/en/copilot/reference/enterprise-administrators/opentelemetry-reference),
  [billing](https://docs.github.com/en/rest/billing/usage)
- **Codex.** From its JSON output, or telemetry you switch on. Totals per turn include reasoning.
  It gave no cost in our run. The model and effort recorded are the settings at the start of a
  conversation. [Automation](https://learn.chatgpt.com/docs/non-interactive-mode),
  [settings](https://learn.chatgpt.com/docs/config-file/config-advanced)
- **Grok Build.** Telemetry needs the Enterprise plan and an administrator to turn it on; the
  usage report needs a team administrator's key and is best read hourly. Telemetry's cost is "not
  an invoice" and can be corrected later. The admin report's charged amount is the one that
  matches team spending. On your own key, telemetry's cost leaves out what the model provider
  charges. [Telemetry
  fields](https://docs.grok.com/build/agents-window/enterprise/opentelemetry-export/wire), [admin
  report](https://docs.grok.com/build/agents-window/account/teams/admin-api)
- **Gemini CLI and Antigravity.** Two products. Our run used Antigravity; the documents are Gemini
  CLI's. Don't assume one does what the other does. Gemini CLI's telemetry includes prompts unless
  `logPrompts` is set to false. [Telemetry](https://geminicli.com/docs/cli/telemetry/)
- **Devin Desktop.** An administrator's report gives compute units per day by person, session and
  product. For three of its five products (`devin`, `cascade` and `terminal`) it shows `0` when the
  figure is *not available*, so a zero there can't be trusted as a zero. The other two are left
  empty. It is for Enterprise plans only; Teams and self-serve customers are refused.
  [Consumption](https://docs.devin.ai/api-reference/v3/consumption/organizations-consumption-daily)
- **Kiro.** An administrator sets up daily files or live events. Live events are best effort and
  can be lost, so use the daily report for totals. Credits it can't tie to a model are labeled
  `unallocated`. [Daily
  report](https://kiro.dev/docs/enterprise/monitor-and-track/user-activity/csv), [live
  events](https://kiro.dev/docs/enterprise/monitor-and-track/user-activity/real-time-events)
- **Cline.** Telemetry you set up and send to your own collector. In our runs, on a ChatGPT plan,
  the dollars were ours at list price.
  [Events](https://docs.cline.bot/enterprise-solutions/monitoring/opentelemetry-events)
- **OpenCode.** From its JSON output, to whoever runs it. How soon isn't confirmed. Reasoning was
  reported *beside* output in our run, so it was added. [Server](https://opencode.ai/docs/server/)
- **Goose.** From its JSON output and a file on the user's machine. Its document says it keeps a
  cost only when the provider gives one, yet our ChatGPT-plan runs showed a list-price cost. Treat
  it as an estimate. [Session data](https://goose-docs.ai/docs/tutorials/clawmetry)

## Business platforms

Only Copilot Studio has a recorded run, on 2026-11-23. It showed no tokens, and the seven credits
are our estimate from published rates, because test chats aren't billed.

| Platform | Model that answered | Tokens | Reasoning count | Link to one request | Time, outcome | Own unit |
|---|---|---|---|---|---|---|
| Copilot Studio | Says so, by activity | No: its credit reports leave them out | ? | No, in its credit reports | Time says so, through telemetry | Says so: Copilot Credits |
| Agentforce | Name only | Says so | ? | Says so | ? | Says so: Flex Credits |
| Gemini Enterprise | Name only | ? | ? | Says so, in traces | Says so | ? Sold by seat |
| ServiceNow | ? | ? | ? | ? | ? | ? Sold as assists |
| Amazon Quick | Name only, for apps | ? | ? | Says so, for chats | Says so, for chats | Says so: agent hours |
| UiPath | ? | Says so | ? | By step in a trace | Says so | Says so: platform or agent units |
| Workato | Says so | Says so, all kinds | Says so | ? | Outcome says so, as totals | One action per prompt |
| n8n | Name only | No, in its trace list | No | By conversation | Says so | Sold by execution |
| Zapier Agents | ? | ? | ? | ? | ? | Says so: activities |
| Dify | ? | Says so | ? | Says so | Time says so | Tokens and a price |

Effort isn't in the table because we found it for none of them. None reports purpose.

- **Copilot Studio.** The agent's Monitor page shows billed credits by kind of activity, a few
  hours late. An administrator's detailed report adds the model used for each activity, and says
  it doesn't give token counts or single conversations. Agents run by a reasoning model are billed
  by tokens, but in credits.
  [Reports](https://learn.microsoft.com/en-us/power-platform/admin/manage-copilot-studio-copilot-credits-capacity),
  [Consumption](https://learn.microsoft.com/en-us/microsoft-copilot-studio/analytics-consumption),
  [rates](https://learn.microsoft.com/en-us/microsoft-copilot-studio/requirements-messages-management),
  [telemetry](https://learn.microsoft.com/en-us/microsoft-copilot-studio/advanced-bot-framework-composer-capture-telemetry)
- **Agentforce.** Input, answer and total tokens in the customer's Data 360, refreshed every five
  minutes, with whether each use was charged. Its maker calls credits worked out from tokens
  "directional". From its maker's blog; the reference page refused our reader. [Usage
  data](https://www.salesforce.com/blog/agentforce-usage-data-model/)
- **Gemini Enterprise.** Counts of sessions, turns and tools, and response times, for someone with
  a monitoring role. Its documents have a page on token use by third-party models that we haven't
  read. [Metrics](https://docs.cloud.google.com/gemini/enterprise/docs/access-metrics),
  [traces](https://docs.cloud.google.com/gemini/enterprise/docs/access-traces-and-spans)
- **ServiceNow.** Its documents didn't load for our reader. Everything stays unknown until a
  person reads them.
- **Amazon Quick.** Agent hours per use, marked as included or extra. Response time is an optional
  field.
  [Logs](https://docs.aws.amazon.com/quick/latest/userguide/monitoring-with-cloudwatch-logs.html)
- **UiPath.** A trace shows tokens, time and units on the step that was charged. Units in traces
  are a preview, and its licensing page has the final word. A step with no mark "is not
  necessarily free". On your own model, one charge covers the whole run and calls aren't metered.
  [Traces](https://docs.uipath.com/agents/automation-cloud/latest/user-guide/agent-traces),
  [licensing](https://docs.uipath.com/agents/automation-cloud/latest/user-guide/licensing)
- **Workato.** New, cached, written, output and reasoning tokens by the model that served them,
  for people with Control plane access. It covers traffic through Workato's own gateway, servers
  and agents. Totals, not single requests. [AI
  usage](https://docs.workato.com/en/control-plane/ai-usage)
- **n8n.** Its traces, a preview, name the model and include prompts unless told not to. Whoever
  runs n8n sends them to their own collector. We found no token count in the list. With your own
  key, the model provider's report has it. [Trace
  fields](https://docs.n8n.io/deploy/host-n8n/keep-n8n-running/trace-executions-with-opentelemetry/span-reference)
- **Zapier Agents.** Activities, where one job can use several. [How usage is
  measured](https://help.zapier.com/hc/en-us/articles/26559132765325-How-is-Zapier-Agents-usage-measured)
- **Dify.** To whoever calls it with an app's key, each reply carries tokens, unit prices, total
  price, currency and time. The price comes from Dify's settings, so treat it as an estimate.
  [Chat reply](https://docs.dify.ai/en/api-reference/chat-messages/send-chat-message)

The harnesses on the matrix's watch list haven't been checked.

## Calling a model directly

| Route | Model that answered | Cached | Reasoning | Request ID | Cost |
|---|---|---|---|---|---|
| OpenAI, both APIs | Says so: a model name in the reply | Says so, inside input | Says so, inside output | Says so | Not in the reply; an administrator's cost report |
| Anthropic Messages | Says so: a model name in the reply | Says so, **beside** input | Says so, inside output | Says so | Not in the reply; an administrator's report with list and discounted amounts |
| Google Gemini | Says so: model version | Says so, inside input | Says so, **beside** output | Says so | Not in the reply |
| Grok API | ? | ? | Says so; whether inside output isn't confirmed | ? | **Says so, in every reply**, after discounts |

- A name in a reply is better evidence than a menu label. It still may not name an exact build.
- Effort is something we send. None of the documents we read promises to confirm what was used.
- Anthropic has two reports. In the older one, use appears in about 30 minutes and cost is daily,
  and it needs an administrator's key. The newer one, a beta, usually updates within 4 hours and
  can take up to 24 hours. Claude Enterprise customers read it with an analytics key. The older
  report leaves out Priority Tier costs, and the newer one counts them as zero because the
  commitment is billed apart. [Older
  report](https://platform.claude.com/docs/en/manage-claude/usage-cost-api), [newer
  report](https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api)
- Other sources: [OpenAI
  replies](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create),
  [OpenAI
  usage](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage),
  [Anthropic replies](https://platform.claude.com/docs/en/api/messages), [Gemini
  replies](https://aistudio.google.com/api-reference/generate-content), [Grok
  costs](https://docs.grok.com/developers/cost-tracking), [Grok
  reasoning](https://docs.grok.com/developers/model-capabilities/text/reasoning)

## Our own agents and custom hosted work

| | Available from the provider | The House keeps today |
|---|---|---|
| Model asked for | Yes | Yes: the model or deployment called |
| Model that answered | Yes | Yes, when the reply says |
| Input and output | Yes | Yes |
| Cached, reasoning | Yes | Yes for the Messages API and OpenAI. For others, only the raw numbers |
| Request ID | Yes | Yes, when the reply carries one |
| Effort | Only what we send | **No**, and none is sent |
| Time, outcome | Yes | In the run record and trace, not on the ledger line |
| Cost | Rarely | Worked out from a price in settings |

A custom agent on a cloud host has one more trap: a **deployment name** is chosen by whoever set
it up. "Our-fast-model" can point to a different model tomorrow. The host's own metrics may list
the model and version behind it, and that is better evidence.

## Two backends, as examples

Neither is required. Everything in the House must work without them.

| Can it show… | Microsoft Foundry | Azure Monitor |
|---|---|---|
| Activity and traces | Yes for prompt, hosted and external agents; workflow agents in preview | Yes: an agents view built on OpenTelemetry |
| Measurements | Yes: tokens, time, errors | Yes: tokens by model and agent, cached against new input |
| Evaluation results | Yes | In preview |
| Links to our inventory and lifecycle | Not found. We would have to import our own fields | Same |
| Cost | Yes, through Azure Cost Management: by project, deployment and agent, 8 to 24 hours later, at your prices, before credits and tax. The project tag and Foundry's own cost page are in preview | Cost view uses tokens; charges are in Cost Management |
| Cost for each accepted outcome | No. That join is ours | No |
| How long it keeps them | Traces for the past 90 days in its portal. The stored logs follow your settings | Your settings |
| Permission needed | Reader roles on the connected logs; more for protected tables; separate access for costs | Same |
| What drives its own bill | The logs it stores in Application Insights, and the model calls evaluations make | Mostly the amount of logs taken in, then how long they are kept |

Content can appear in these traces, so the [privacy contract](privacy.md) applies before anything
is sent. A dashboard shows what it was sent. It isn't proof that a control works.

**Not covered yet**, and still to do for #382: setup steps, choice of region, sampling, how to
turn an adapter off and remove it, the neutral adapter contract, the local replay example, and a
mark of available, imported or unsupported for every signal.

Sources: [Foundry
observability](https://learn.microsoft.com/en-us/azure/foundry/concepts/observability),
[tracing](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/trace-agent-setup),
[costs](https://learn.microsoft.com/en-us/azure/foundry/concepts/manage-costs), [model
metrics](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/monitor-models);
[Azure Monitor agents](https://learn.microsoft.com/en-us/azure/azure-monitor/app/agents-view),
[Azure Monitor
costs](https://learn.microsoft.com/en-us/azure/azure-monitor/fundamentals/cost-usage).

## What can be priced

| How it is sold | What we can say | What we need |
|---|---|---|
| By token, on your own key | A rate-card cost, if every kind of token is counted | A dated price list; an invoice to confirm |
| By credit or unit, with a public price | Units × price | The unit count from the product, not from tokens |
| By credit or unit, no public price | Units only | The contract price |
| By seat or flat plan | The fee, and a share by a stated rule | The invoice, the period and the rule |
| Inside an allowance | No added cost, plus a share of the fee | How much allowance was left |

A plan's name never tells us tokens, a model version or a cost.

## The six questions a customer can ask

| Question | Honest answer today |
|---|---|
| Which exact model did the work? | Documented on most direct routes and for three products, proven on none by us. Elsewhere, the name we have |
| How many tokens, and what kind? | Good for most coding tools and direct calls. Patchy for business platforms |
| How hard was it told to think? | Claude Code and Codex say. Otherwise only if we set it ourselves |
| What was it for? | Only if someone tells us |
| Can we trace one request from start to finish? | On direct calls and several coding tools. Rarely across products |
| What did it really cost? | From an invoice or the biller's report. Everything else is an estimate |

## Before code relies on this

Made-up examples are checked offline: a direct model call, a harness, a custom hosted agent and a
product that sells credits, each with some fields missing, to prove that missing stays missing. The
first and third also go through the hosted server's own code. The harness and the credit product are
inventions, because the House has no code that reads either. Today's ledger can't hold a line with
only credits: it needs dollars or tokens.
Every "Says so" stays a claim until a live test, which needs separate approval. Harness names here
are short forms of the matrix's; #290, #279 and #280 are open, so their permanent IDs come later.

## Decisions for the owner

1. **Start with our own agents?** *Decided 2026-12-25: yes*, and built. Four dropped
   facts, no vendor, no new access.
2. **Which harnesses matter most next?** *Recommended:* the ones in use, and those with a token
   count already seen.
3. **Is a model name without proof good enough for reports?** *Recommended: yes, if labeled "model
   asked for".*
4. **Who reads the ServiceNow, Agentforce and Gemini Enterprise pages** our reader couldn't, or
   didn't? A person with a browser is enough.
