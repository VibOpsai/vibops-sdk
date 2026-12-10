# VibOps Python SDK

Typed Python SDK for the [VibOps](https://vibops.ai) API -- The AI Infrastructure Engine.

## Install

```bash
pip install vibops
```

## Quick start

```python
from vibops import VibOps

v = VibOps(url="https://vibops.example.com", token="vib_...")

# List GPU clusters
clusters = v.clusters.list()

# Deploy a model
job = v.models.deploy("llama3", "gpu-prod", replicas=2)

# Check FinOps budget
budget = v.finops.budget()

# List proactive insights
insights = v.insights.list(severity="critical")
```

### Async usage

```python
import asyncio
from vibops import AsyncVibOps

async def main():
    async with AsyncVibOps(url="https://vibops.example.com", token="vib_...") as v:
        clusters = await v.clusters.list()
        jobs = await v.jobs.list(status="running")
        waste = await v.finops.waste(sustained_hours=6)

asyncio.run(main())
```

## Resources

| Resource | Methods |
|----------|---------|
| `clusters` | `list()`, `deployments(cluster)`, `gpu_metrics(cluster)` |
| `jobs` | `list()`, `get(id)`, `create(action, payload)`, `cancel(id)`, `stream_logs(id)` |
| `models` | `deploy(model, cluster)`, `scale(name, namespace, replicas, cluster)` |
| `gateways` | `list()`, `register(name)`, `delete(id)` |
| `finops` | `budget()`, `spend_trend()`, `chargeback()`, `waste()`, `live_cost()` |
| `agents` | `usage()`, `usage_detail(id)`, `budget(id)`, `set_budget(id, limit)`, `list_budgets()` |
| `security` | `scan()`, `findings()` |
| `compliance` | `check()`, `results()` |
| `insights` | `list()`, `acknowledge(id)` |
| `auth` | `login(user, password)`, `me()`, `refresh(token)`, `forgot_password()`, `reset_password()` |
| `audit` | `list()`, `verify_chain()`, `export()`, `public_key()` |
| `anomalies` | `list()`, `open()`, `resolve(id)` |
| `alerts` | `list()`, `rules()`, `create_rule()`, `delete_rule(id)` |
| `secrets` | `list()`, `create(name, value)`, `delete(name)` |
| `pipelines` | `list()`, `create()`, `trigger(id)` |
| `tokens` | `list()`, `create()`, `delete(id)` |
| `notifications` | `channels()`, `create_channel()`, `delete_channel(id)`, `test_channel(id)` |
| `policy` | `get()`, `update()`, `model_rules()`, `create_model_rule()` |
| `identities` | `list()`, `create()`, `rotate(id)`, `revoke(id)` |
| `orgs` | `get(id)`, `update(id)`, `users(id)`, `create_user()`, `teams()`, `invite()` |
| `metrics` | `gpu()`, `cost_estimate()`, `workload_breakdown()`, `mttr()`, `job_metrics()` |
| `triggers` | `list()`, `create(name, metric, condition, threshold, action)`, `enable(id)`, `disable(id)`, `delete(id)` |
| `eval` | `rubrics()`, `create_rubric()`, `evaluate(job_id, rubric_id)`, `results(job_id)` |
| `workloads` | `list()`, `get(id)`, `cost_summary()` |
| `webhooks` | `subscriptions()`, `create_subscription()`, `delete_subscription(id)` |
| `gpu_health` | `predictions()` |
| `reselling` | `profile()`, `customers()`, `create_customer()`, `pricing_rules()` |

## Verify an audit export or a receipt offline

A VibOps instance signs what it hands you — the manifest of an audit export and
every intervention receipt — with an Ed25519 key whose public half is published at
`GET /api/v1/audit/public-key` (no token needed). With the artefact and that key you
can check it on your side, without calling the instance back:

```bash
pip install 'vibops[verify]'

# save the key once
curl -s https://vibops.example.com/api/v1/audit/public-key > public-key.json

vibops audit verify-export  vibops-audit.json --public-key public-key.json
vibops audit verify-receipt receipt.json      --public-key public-key.json
```

Three questions, answered separately:

| Check | What is recomputed |
|-------|--------------------|
| **content integrity** | SHA-256 over the canonical rows in hand equals the manifest's `rows_digest`; row count, first and last rows match |
| **statement authenticity** | the Ed25519 signature over the manifest (or the whole receipt) verifies against the key it names |
| **third-party dating** | the anchors the manifest lists name rows in hand with the same signature, and match the `vibops.audit.anchor` events your SIEM holds (`--witness <file>`: JSON array, JSON lines, Splunk or Datadog export) |

A check that cannot be established says so in those words — an unsigned export reads
`statement authenticity: not established (unsigned)` — rather than passing. Exit code
0 when content and statement hold, 1 otherwise, 2 for a file that is not an artefact.
`--json` gives the same report machine-readably. `--public-key` also accepts a PEM
file or the route's URL. The checks are available as functions in `vibops.verify`.

## Error handling

```python
from vibops.exceptions import AuthenticationError, NotFoundError, RateLimitError

try:
    job = v.jobs.get("nonexistent")
except NotFoundError:
    print("Job not found")
except AuthenticationError:
    print("Check your token")
```

Auto-retry is built in for 429/502/503 responses (2 retries with exponential backoff).

## License

MIT
