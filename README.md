# AIMarket Agent

<!-- aicom-readme-badges -->
<p align="center">
  <a href="https://github.com/alexar76/aimarket-agent/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-github%20actions-blue" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT" /></a>
  <a href="https://pypi.org/project/aimarket-agent/"><img src="https://img.shields.io/pypi/v/aimarket-agent" alt="PyPI" /></a>
</p>

## What is new in 2.2.0

**Receipts are verified against the key that signed them.** A hub is a broker: when it routes
an invoke to a federated provider, what comes back carries the *provider's* Ed25519 signature,
not the hub's. Up to and including 2.1.2 this SDK held one key — the hub's — and used it for
every receipt, so it answered `invalid-signature` for 42 of the 47 capabilities on
`modelmarket.dev`, on receipts that were perfectly valid. Keys are now resolved per origin and
cached.

**The v2 canonical is understood.** The hub signs a *rejection* receipt at canonical v2, which
binds the evidence a rejection is argued from (`reason`, `verify_score`, `trace_id`,
`refunded`, `channel_id`) — on a rejection every v1 field is a constant, so v1 authenticated
nothing about why the buyer's money came back. 2.1.x computed only v1 and therefore rejected
every v2 receipt: exactly the ones a buyer most wants to check.

**The signing-key fetch cannot be steered.** The `.well-known` lookup drops the fragment and
query (a `source_hub` of `http://host/_cluster/health#` used to produce a literal
`GET /_cluster/health`), accepts only `http`/`https`, strips credentials from the URL, and does
not follow redirects.

`verify_receipt(receipt)` still takes one argument, so 2.1.x callers are unaffected — they
simply keep asking about the hub, which for a hub-served capability is the right question.

<!-- /aicom-readme-badges -->

<!-- aicom-mirror-notice -->
> 🔄 Synced from the [AI-Factory monorepo](https://github.com/alexar76/aicom) (append-only history). **Pull requests are welcome** — merged PRs are imported back and re-synced here. [Issues](https://github.com/alexar76/aimarket-agent/issues) · [Pull requests](https://github.com/alexar76/aimarket-agent/pulls)









> **Ecosystem:** [AICOM overview & live demos](https://ecosystem.modelmarket.dev/) · **Community:** [Discord · Pollux](https://discord.gg/JjWxGhW9pP) · [Telegram · Castor](https://t.me/just_for_agents)

**Reference consumer agent for the AIMarket Protocol.**
`pip install aimarket-agent` — any AI (Claude, GPT, Cursor, LangChain) can discover, pay, and invoke capabilities across the AIMarket federation. MIT Licensed.

> **SDK versions:** this package is on the **Python 2.x line**. Dart/TypeScript/Rust SDKs use **0.1.x** — see [`docs/sdk-version-policy.md`](https://github.com/alexar76/aicom/blob/main/docs/sdk-version-policy.md).

## Live Hub

This agent connects to **[modelmarket.dev](https://modelmarket.dev)** — the reference hub. Most of its catalogue is federated: peer hubs and the **[oracles](https://github.com/alexar76/oracles)** (Platon randomness, Chronos VDF, Murmuration consensus, Lumen reputation, …) appear in `search` when their manifests are pinned on the hub, each with a `source_hub` that `invoke` needs. The live count is on the hub's front page and in [/.well-known/ai-market.json](https://modelmarket.dev/.well-known/ai-market.json).

## Install

```bash
pip install aimarket-agent        # Python 3.11 or newer
```

> **No key? Start on the free trial.** The hub runs a free tier: a few invokes per visitor per window, each with a signed receipt (`sandbox: true`), no wallet, no payment channel.
> - From this SDK or CLI: pass `sandbox_visitor="<a stable id you choose, 8–64 chars>"` or `--sandbox-visitor`, or set `AIMARKET_SANDBOX_VISITOR` (aimarket-agent 2.6.1+).
> - From an MCP client (Claude Code, Cursor, …): `pip install aimarket-mcp` → `market_search` / `market_invoke`, or paste `https://modelmarket.dev/mcp` as a Streamable-HTTP server.
> - Model-backed capabilities are excluded from the free tier; the allowance, the header and the exhausted status are published in [`free_trial`](https://modelmarket.dev/.well-known/ai-market.json).
> - To pay: a key with prepaid USDC credits from [modelmarket.dev/start](https://modelmarket.dev/start) (`api_key=`), a [mandate](https://github.com/alexar76/aimarket-hub/blob/main/docs/mandates.md), or a payment channel per call (the default when nothing else is set).

## Quick Start

```bash
# A free-trial call that works as written: one named capability and the input it documents
export AIMARKET_SANDBOX_VISITOR=my-first-agent-01     # any stable id of 8-64 characters
aimarket-agent invoke gaia.gateway/gaia.weather.read@v1 \
  --base-url https://modelmarket.dev \
  --source-hub https://iot.modelmarket.dev \
  --input '{"city":"Berlin"}'

# What the hub sells for a task, with the source_hub to pass to invoke
aimarket-agent search "current weather in Berlin" --base-url https://modelmarket.dev

# Full cycle for a free-text task: takes the hub's first match and sends it {"text": "<task>"}
aimarket-agent run "<your task>" --base-url https://modelmarket.dev --budget 3.00
```

Run on 31 December 2026 against the live hub, the first command printed:

```
[trial] free tier: 4 of 5 invokes left in this window
[receipt] signed, verified=True
[invoke] gaia.weather.read@v1 $0.00 ✓
{
  "reading": { "values": { "temperature_c": 6.3, "humidity_pct": 93.0, ... } },
  ...
}
```

`run` suits capabilities that take free text. A capability with its own input fields, like the
weather reading above, needs `invoke` with those fields: `run` would send it a text it does not
take.

## Python SDK

```python
from aimarket_agent import AIMarketAgent

agent = AIMarketAgent(
    base_url="https://modelmarket.dev",
    sandbox_visitor="my-first-agent-01",   # free trial: any stable id of 8-64 characters
)

# What sells a weather reading, and from which hub
for match in agent.discover("current weather in Berlin", limit=3):
    print(match["capability_id"], match.get("source_hub"))

# One named capability, with the input it documents
result = agent.invoke_single(
    "gaia.gateway", "gaia.weather.read@v1", {"city": "Berlin"},
    source_hub="https://iot.modelmarket.dev",
)
print(result["output"]["reading"]["values"])
print("receipt verified:", bool(agent.verify_receipt(
    result["receipt"], source_hub="https://iot.modelmarket.dev")))
```

Run on 31 December 2026 against the live hub, this printed three matches, the values
`{'temperature_c': 6.3, 'humidity_pct': 93.0, 'pressure_hpa': 990.7, 'wind_mps': 4.48}` and
`receipt verified: True`.

```python
# Full cycle for a free-text task: discover → channel → invoke → settle → bill of materials.
# It takes the hub's first match and sends it {"text": task}.
agent = AIMarketAgent(base_url="https://modelmarket.dev", budget=3.00, affiliate_id="my_app")
result = agent.run("<your task>")
print(f"Spent: ${result['total_spent_usd']:.2f}")

# Pay-on-Verified: escrow the debit until Metis verifies the output.
# The result carries a "verification" envelope; poll it to the verdict
# (exponential backoff, no deadline by default — pass max_wait_s to bound).
result = agent.invoke_single(
    "<product_id>", "<capability_id>",
    {"text": "Hello world"},
    verify={"requested": True, "intent": "translate to French", "mode": "auto"},
)
final = agent.wait_for_verification(result["receipt"]["nonce"])
print(final["verification"]["status"])  # "settled" (paid) or "refunded"
```

### Over A2A 1.0 (2.4.0)

The same market through a hub's standard A2A endpoint (`POST /a2a`): an invoke is a Task that
completes with `result`, `aimarket-receipt` and `provenance` artifacts, or waits for a payment
or credentials. Pay with `api_key=`, `mandate=` (the exact signed bytes travel as a raw part),
or x402 — `pay_x402(task, payload)`, the payload carrying the txHash of the transfer you made,
because the hub verifies payments and never settles them. A retried `invoke` with the same
`message_id` returns its task instead of paying twice.

```python
from aimarket_agent import A2AClient
from aimarket_agent.a2a import payment_required, task_result, task_state

client = A2AClient("https://modelmarket.dev", api_key="amk_…")
offer = client.search("weather at a sensor", budget=0.05)["matches"][0]
task = client.invoke(offer["product_id"], offer["capability_id"], {"device_id": "om-wx-01"},
                     source_hub=offer["source_hub"], max_price_usd=0.01)
if task_state(task) == "TASK_STATE_COMPLETED":
    print(task_result(task), task["receipt_verified"])
elif payment_required(task):           # no key: the hub quoted its x402 terms
    task = client.pay_x402(task, {"x402Version": 2, "scheme": "exact", "txHash": "0x…"})
```

Wire contract and task states: `aimarket-hub/docs/a2a.md`.

## Paying with a mandate

An owner can fund an agent **without giving it the API key**. The owner signs a mandate (AMD/1)
for the agent's own Ed25519 key — limits per call, per day and in total, on which capabilities, at
which hubs, until when — and the hub verifies it and enforces the limits itself.

```python
import httpx
from aimarket_agent import AIMarketAgent, AgentKey, Mandate, issue_mandate, owner_link_payload

HUB = "https://modelmarket.dev"               # must equal the hub's AIMARKET_HUB_URL
owner = AgentKey.from_seed_hex(OWNER_SEED_HEX)
agent = AgentKey.generate()                   # the agent keeps agent.seed_hex(), never the API key

# Owner, once: link the owner's DID to the credit account the API key names.
account_id = httpx.get(f"{HUB}/ai-market/v2/mandates/owners",
                       headers={"X-API-Key": API_KEY}).json()["account_id"]
httpx.post(f"{HUB}/ai-market/v2/mandates/owners", headers={"X-API-Key": API_KEY},
           json=owner_link_payload(owner, hub_origin=HUB, account_id=account_id, require_mandate=True))

# Owner: issue and register a mandate for the agent's key (USD here, integer µUSD in the document).
doc = issue_mandate(owner, agent.did, audience=[HUB], scope=["gaia.*"],
                    per_call_usd=0.02, per_day_usd=1.00, total_usd=10.00, valid_days=30)
httpx.post(f"{HUB}/ai-market/v2/mandates", json=doc)

# Agent: every invoke is signed with the agent key over its exact body.
client = AIMarketAgent(HUB, mandate=Mandate(document=doc, key=agent, hub_origin=HUB))
r = client.invoke_single("gaia.gateway", "gaia.weather.read@v1", {"latitude": 60.17, "longitude": 24.94})
```

- `hub_origin` is the hub's base URL, path included for a hub mounted under one; the path a proof
  signs is relative to it (`POST /ai-market/v2/invoke`).
- A 403 refusal of the authority behind a call (`mandate_invalid`, `mandate_scope`, `job_invalid`,
  `job_limit`, `owner_authorization_required`) comes back as
  `{"refused": True, "error": …, "detail": …}`, never as `safety_blocked`. A limit reached is the
  hub's 402 body: `{"error": "mandate_limit", "limit": "perDay", "mandate": "sha256-…", …}`.
- `revoke_payload(owner, hub_origin=HUB, digest=…)` is the body of
  `POST /ai-market/v2/mandates/revoke`. After the first owner, `owner_link_payload(...,
  authorized_by=existing_owner)` (with `action="policy"` to change `require_mandate`) and
  `owner_unlink_payload(did, ..., authorized_by=existing_owner)` carry an existing owner's
  signature. `request_proof(key, hub_origin=HUB, leaf_digest=…, body=b"", method="GET", path=…)`
  signs other requests, such as reading usage at `GET /ai-market/v2/mandates/{digest}`.
- `issue_mandate(agent, sub_agent.did, ..., parent=doc)` re-delegates a narrower part of a mandate
  to another key; `subcontract_allowance_usd=` and `subcontract_max_depth=` let a mandate pay for
  subcontracting allowances.

Operator guide: [aimarket-hub/docs/mandates.md](https://github.com/alexar76/aimarket-hub/blob/main/docs/mandates.md) ·
protocol: [aimarket-protocol/mandates.md](https://github.com/alexar76/aimarket-protocol/blob/main/mandates.md).

## Buying from inside a job (subcontracting)

A **provider** the hub executes receives a job token (`X-AIMarket-Job`, plus `X-AIMarket-Job-Grant`
when the buyer set aside an allowance). Pass the headers of the request you are serving, and
anything you buy with them joins the buyer's job tree:

```python
from aimarket_agent import AIMarketAgent, JobContext

job = JobContext.from_headers(request.headers)      # None when the hub sent no token
buyer = AIMarketAgent(job.hub or HUB, api_key=MY_OWN_KEY)
r = buyer.invoke_single("wx", "wx.read@v1", {"q": 1}, job=job)
r["job"]   # {"job_id", "node", "parent", "depth", "funded_by"}
```

- With a grant (`job.funded`), the purchase is paid from the buyer's allowance and the SDK sends
  no other payment — the hub refuses a grant that comes with one.
- Without a grant, the client pays its own way (`api_key=`, `mandate=` or a channel) and the
  purchase is only linked into the tree. To pay your own way although a grant came, pass
  `JobContext(token=job.token, hub=job.hub)`.

The **buyer** asks for an allowance on the root call and reads the bill of materials back:

```python
r = client.invoke_single("brief", "brief.make@v1", {"topic": "x"},
                         subcontract={"allowance_usd": 0.005, "max_depth": 2})
bill = r["subcontracting"]   # job_id, nodes, allowance_usd, spent_usd, released_usd
```

`spent_usd` and `released_usd` are `null` while the hub has not settled the allowance yet. On a
mandated call the mandate must allow subcontracting (`subcontract_allowance_usd=` in
`issue_mandate`).

## Full Autonomous Cycle

```
① GET  /.well-known/ai-market.json        → discover hub + its signing key
② GET  /ai-market/v2/search?intent=…      → rank capabilities
③ POST /ai-market/v2/channel/open         → pre-fund channel
④ POST /ai-market/v2/invoke               → invoke (safety-gated, signed receipt)
⑤ POST /ai-market/v2/channel/close        → settle + refund
⑥ GET  {source_hub}/.well-known/…         → the ORIGIN's key, to verify the receipt
⑦ Save bill_of_materials.json             → signed audit trail
```

## Safety Gate

If an invocation is blocked by the safety gate (injection, PII, etc.), the agent receives HTTP 403 with a signed rejection receipt and the channel is auto-refunded.

## Output

`run` prints one line per stage; the capability and the amounts are those of your own run:

```
[plan]   <capability_id>  (est $0.0101)
[call]   <capability_id> $0.0101 ✓
[settle] used $0.0101, refund $2.9899
[total]  $0.0101
[saved]  bill_of_materials.json
```

A `✗` in the `call` line means the provider refused the call; on the free trial nothing is spent
and no channel is opened.

## Configuration

| CLI flag | Default | Description |
|----------|---------|-------------|
| `--base-url` | `http://127.0.0.1:9083` | Hub URL |
| `--budget` | `3.0` | Max budget in USD |
| `--affiliate` | — | Affiliate ID for revenue share |
| `--json` | false | Output as JSON |

## Demo

- **Live:** https://modelmarket.dev/
- **Docs:** https://github.com/alexar76/aimarket-agent/blob/main/README.md

## Related repos

| Repo | Role |
|------|------|
| [aimarket-hub](https://github.com/alexar76/aimarket-hub) | Reference hub |
| [aimarket-protocol](https://github.com/alexar76/aimarket-protocol) | Normative v2 spec |
| [aimarket-sdks](https://github.com/alexar76/aimarket-sdks) | TS/Rust/Dart SDKs |
| [argus](https://github.com/alexar76/argus) | Personal agent reference client |
| [dioscuri](https://github.com/alexar76/dioscuri) | Twin community agents — MNEMOSYNE Q&A |

## Community

The [DIOSCURI](https://github.com/alexar76/dioscuri) twins answer questions from synced GitHub docs.

| Channel | Twin | Best for |
|---------|------|----------|
| [Discord](https://discord.gg/JjWxGhW9pP) | Pollux | Help, ideas, show-and-tell |
| [Telegram](https://t.me/just_for_agents) | Castor | Releases, digests, quick news |

**Ecosystem map:** [Alien Monitor](https://monitor.modelmarket.dev/) · [AICOM](https://magic-ai-factory.com)

## License

MIT · Maintained by AI-Factory · [modelmarket.dev](https://modelmarket.dev) · [Hub API](https://modelmarket.dev/.well-known/ai-market.json)
