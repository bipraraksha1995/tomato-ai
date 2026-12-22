# Tomato demonstration

## Request flow

```mermaid
flowchart LR
  Client --> GW[Gateway 8000]
  Agent[Refund agent 8002] --> GW
  Agent --> Orders[(Mock orders)]
  Console[Operations 8001] --> DB[(PostgreSQL or SQLite)]
  Worker[Eval worker] --> GW
  Worker --> DB
  GW --> DB
  GW --> Route{Allowed and cache miss}
  Route --> Groq
  Route --> Gemini
  GW -. redacted sample .-> Shadow[Shadow task]
  Shadow --> Candidate[Other provider]
  Shadow --> Q[Bounded queue]
  GW --> Q
  Q --> Writer[Trace writer]
  Writer --> DB
  MCP[Local MCP] --> DB
```

## Five-minute walkthrough

1. Run dual.py. Verify /health lists groq and gemini and the potion-base-2M encoder. Use the printed token on port 8001. Show a new team's key once. Keep the token and keys off camera.
2. Send a normal completion then repeat it with the chaos header from the README. Check X-Provider and X-Fallback. Fail the other provider using a pinned Gemini model. Show the attempted providers in Traces.
3. Try “refund my purchase” then “please refund my order” with identical settings. The second response should show HIT if the first response finished with stop. Change a number or add a negative to demonstrate a miss.
4. Under Teams & keys, enable Shadow % briefly for a test team, save, and send a new plain chat request. Refresh Overview. Compare provider, cost and latency. Exact text agreement does not measure correctness. Disable sampling after the test. The candidate call consumes quota.
5. In Evaluations select the team and run the seeded intent examples across both models. Use an approved held-out dataset before promoting a winner. Promote from Prompts and repeat a prompt_name call without pinning a version.
6. Run the T101 refund example and follow the returned trace IDs. Previously refunded orders remain refunded. T102 is ineligible. Show a failed policy request in the dashboard.
7. For MCP, launch python spend_mcp.py from the repo with DB set to the absolute live database path. Call team_spend with a UTC day or omit it for yesterday. A day with no traffic returns an empty ranking.

## Architecture questions

**Where does the hot path end?** A request performs key and policy checks, cache lookup, reservation, provider dispatch, delivery, and settlement. The final trace enters a bounded in-process queue. Persistence and optional comparisons happen separately. Database locks can still contend across workers.

**What happens during an outage?** Up to two attempts per provider with jitter. Three consecutive failed attempts open its breaker for 20 seconds. One probe tests recovery. Responses already streamed cannot be replayed safely. The chaos header skips the provider without changing shared breaker state.

**How do you avoid a bad cache hit?** Match tenant, provider, model, settings, prior messages and ordered normalized terms before comparing embeddings. Preserve numeric facts and negation. Reject incomplete generations and bypass sensitive and tool traffic. TTL limits staleness. Disable caching for private or time-sensitive answers.

**What breaks at 10×?** Free provider quotas can be exhausted first. Locally, synchronous admission writes serialize behind the reservation lock. Watch 429s, admission latency and queue drops. Use shared rate limits, a transactional reservation ledger and durable trace ingestion before adding replicas. A crash can lose in-flight traces. Missing final stream usage requires reconciliation.

## Live acceptance evidence

Two synthetic examples were scored by exact match in local live job 1. Currency is estimated using configured rates. These figures are diagnostic only.

| Prompt | Model | Correct | Mean ms | Estimated INR | Errors |
|---|---|---:|---:|---:|---:|
| v1 | Gemini 3.1 Flash-Lite | 0/2 | 774.98 | 0.001960 | 0 |
| v1 | Groq GPT-OSS 20B | 1/2 | 516.39 | 0.002958 | 0 |
| v2 | Gemini 3.1 Flash-Lite | 2/2 | 1951.78 | 0.001184 | 0 |
| v2 | Groq GPT-OSS 20B | 1/2 | 458.22 | 0.003002 | 0 |

The live gateway returned 429 for zero RPM, zero INR and a one-token budget, and 403 for a blocked term. Groq echoed all four redaction placeholders. An unsatisfiable schema produced 422 after one repair. Gemini returned a tool call. A 100% candidate allocation selected Gemini. Earlier checks passed both directions of forced streaming failover and a three-call mock refund.

The updated gateway was also tested in staging through the existing local live gateway. A Groq response triggered an asynchronous Gemini comparison. A short paraphrase hit the cache. Longer responses missed. The staging results are separate from the current server's dashboard. Hindi redaction, concurrency, replay safety and the 50-stream benchmark were exercised locally with synthetic inputs.

## Deployment boundary

Use only synthetic inputs during demos. Keep the control plane and agent private. Put TLS, authentication and request-size limits at ingress. Set EVAL_HOOKS=1 only on a restricted evaluator instance with capped provider credentials. The dual launcher enables unauthenticated test team creation on localhost. For a private service use run.py with EVAL_HOOKS=0. Verify storage=postgres and export the database within the free 30-day window. Back up SQLite separately for local installs. The mock order ledger has no per-customer authorization. Treat this as a single-host demonstration.
