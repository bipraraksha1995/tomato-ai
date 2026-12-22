# Tomato AI Platform

Single-host Python 3.13 implementation. The gateway, admin API/UI, eval worker and refund agent run as separate processes. PostgreSQL on Render or local SQLite WAL holds configuration, reservations, vectors, jobs, mock orders and traces. A queue feeds a trace writer thread. Offline mode adds a deterministic HTTP fixture service.

[Architecture, demo script, live results and operational limits](WALKTHROUGH.md)

## First install

Use Python 3.13. From the project directory in PowerShell run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe vectors.py
```

## Groq + Google Gemini

Stop the old launcher with Ctrl+C. Run `.\.venv\Scripts\python.exe .\dual.py` in PowerShell. Enter Gemini then Groq keys (https://console.groq.com/keys) at the hidden prompts. Get a Gemini key at https://aistudio.google.com/apikey. The launcher keeps openai.db, generates a fresh admin token and enables local evaluation hooks on loopback only. The chaos names are groq and gemini. Never expose test hooks publicly. Both providers can incur charges. Run verify_live.py --paid with TOMATO_KEY in a separate terminal to test the running gateway.

## OpenAI only (optional)

After installing dependencies, run `.\.venv\Scripts\python.exe openai_only.py`. Enter the API key at the hidden prompt if needed. The launcher prints a temporary admin token for http://127.0.0.1:8001. It uses openai.db, disables test hooks and does not save the key. Requests may incur OpenAI charges. Evals use one model. Cross-provider fallback and A/B comparison require a second provider.

## Offline fixture mode on Windows

From the repository root in PowerShell, run

```powershell
$env:ADMIN_TOKEN = [guid]::NewGuid().ToString("N")
$env:ADMIN_TOKEN
$env:DEMO = "1"
$env:EVAL_HOOKS = "1"
$env:DB = "demo.db"
.\.venv\Scripts\python.exe run.py
```

Open [Operations](http://127.0.0.1:8001), enter the printed admin token, then select Teams & keys. Create a team and copy the one-time key. Use Refresh to reload data. Admin routes require a bearer admin token. The API docs are at /docs on ports 8000, 8001 and 8002. Stop the stack with Ctrl+C.

Alternatively run `docker compose up --build` with ADMIN_TOKEN, DEMO and EVAL_HOOKS exported. Compose uses a named data volume and binds ports to localhost. Docker was unavailable during local testing.

### Exercise the contract

In another PowerShell window, the following creates a test team, forces fallback, and invokes the agent. Test hooks default off. Only enable them in an isolated evaluation environment. Anyone reaching those endpoints can mint a billable key.

```powershell
$base = "http://127.0.0.1:8000"
Invoke-RestMethod "$base/api/eval/providers"
$team = Invoke-RestMethod "$base/api/eval/team" -Method Post -ContentType application/json -Body '{"rpm":60,"budget_inr":50,"blocked_topics":["gambling"]}'
$headers = @{Authorization="Bearer $($team.api_key)"}
$body = '{"model":"auto","messages":[{"role":"user","content":"Where is my order?"}],"stream":true}'
curl.exe -N "$base/v1/chat/completions" -H "Authorization: $($headers.Authorization)" -H "Content-Type: application/json" -H "X-Tomato-Chaos: fail-provider=groq" --data-raw $body
Invoke-RestMethod "http://127.0.0.1:8002/refund" -Headers $headers -Method Post -ContentType application/json -Body '{"order_id":"T101"}' | ConvertTo-Json -Depth 8
```

T101 is eligible for â‚¹349 once. T102 is ineligible. The mock orders are shared across teams. The agent constrains tool calls to the requested ID and checks eligibility in SQL. Inspect trace IDs in Traces. This is a mock ledger without customer authentication.

### Live provider verification

For two providers set OPENAI_ONLY=0 in both terminals. Set GROQ_API_KEY and GEMINI_API_KEY in the process environment using your secret manager. Set DEMO=0, EVAL_HOOKS=0 and DB=live.db, then restart run.py. Use a fresh database for each mode. No automatic switch to fixtures occurs. Set TOMATO_KEY to a key issued by the live console and run `.\.venv\Scripts\python.exe verify_live.py --paid` from a second terminal. This uses paid calls and updates mock order T101. It checks both providers in streaming and JSON modes, rejects silent failover and verifies agent tool execution. See WALKTHROUGH.md for live results.

The configured models are openai/gpt-oss-20b hosted by Groq and gemini-3.1-flash-lite. Override with GROQ_MODEL and GEMINI_MODEL. GROQ_IN/OUT and GEMINI_IN/OUT are illustrative INR per million input/output tokens (7/26 and 22/130). Replace with contract rates before billing. Model availability, usage reporting and supported tool parameters require live verification.

## Walkthrough

- **Hot path.** Validate the key, apply rolling 60-second RPM, resolve a prompt, check policy, redact, look up cache, reserve budget, dispatch and relay. Settle reported usage synchronously and enqueue metadata without waiting for trace persistence. X-Trace-Id, X-Provider, X-Cache and X-Fallback describe the response when applicable. Nonstreaming hits consume RPM and zero model tokens. The API supports one choice. JSON-schema streams buffer until validated. One repair call gets a separate reservation.
- **Resilience.** Explicit models prefer their provider. Unknown names including auto use team policy. Cheapest compares the sum of configured input and output rates. Fastest uses exponentially smoothed time to initial upstream response. Quality prefers Gemini by configuration. There is one jittered retry for transient failures, then fallback. Three consecutive failed attempts open a process-local breaker for 20 seconds. One half-open probe may resume traffic. Chaos skips a provider without poisoning global state. After a stream starts, a failure produces an error instead of replaying tool calls.
- **Limits.** Each team has lifetime token and INR caps. Database write transactions reserve estimated prompt bytes plus padding and maximum output, priced conservatively across providers. Default output cap is 512. Set max_tokens lower for small budgets. Holds expire after five minutes. Successful responses settle using upstream usage. Missing final usage, disconnects, failed upstream work and exceptionally long streams can cause undercounting. Reconcile provider invoices before production use.
- **Cache.** Run vectors.py to download and verify the pinned [potion-base-2M checkpoint](https://huggingface.co/minishlab/potion-base-2M) (MIT). The gateway averages WordPiece vectors after domain normalization and falls back to hashed vectors when weights are absent. Check /health for the active encoder. Cosine similarity must meet the team threshold (default 0.97), TTL defaults to 600 seconds. The key includes team, provider/model, history, settings and ordered normalized terms including numbers and negatives. The narrow vocabulary intentionally limits recall. Streams, tools, schema requests, redacted inputs, nonzero temperature, experiments and chaos bypass it. Use no_cache=true for personalized or changing facts. Similarity cannot guarantee equivalence.
- **Guardrails.** Regexes cover phone numbers including Devanagari digits and spoken Hindi digit sequences, email, Aadhaar and PAN. Blocked topics use case-insensitive substring checks. No message body is written to trace records. Rules can miss obfuscation or redact unrelated identifiers. Keep sensitive data out of templates and datasets. Configure ingress request-size limits and TLS before network exposure.
- **Prompt registry.** Use Prompts to add immutable versions with {text} variables. Promote to change the live version. Send {"model":"auto","prompt_name":"intent","variables":{"text":"I want a refund"}} to chat completions, optionally pin prompt_version. Evaluations accepts a dataset, two versions and a team. Refresh to see exact-match accuracy, latency, errors and INR across both models. A fallback counts as an error for the requested model. Jobs use a temporary team key. A killed worker can leave a running job or key behind.
- **Online comparison.** Set candidate_percent to 10 in team settings to reverse provider order on a random 10% of policy-routed calls. Overview compares p95, error rate and spend by arm over the last 1,000 requests. Set shadow_percent separately for asynchronous comparisons on fresh plain completions. Sampling defaults off and is limited to eight concurrent background jobs. The report shows latency, estimated cost and exact agreement. Candidate tokens count against team budgets. Samples skip tools, streams, schema requests, forced failures and evals.
- **MCP.** Launch spend_mcp.py over stdio with the virtual environment interpreter and DB pointing to the absolute database path. The team_spend tool accepts an optional ISO day, defaults to yesterday UTC and ranks trace spend. Restrict database access to trusted operators.
- **At 10Ã— traffic.** Serialized budget transactions and synchronous admission can stall the event loop. The per-process 10,000-event queue can drop traces on overflow or shutdown. Check /health for queued and dropped counts. Move reservations to a transactional shared ledger, RPM to Redis, traces to a durable broker and separate analytics store, and cache retrieval to a tenant-filtered vector index before scaling horizontally.

## Verification

Tests use ports 18000â€“18003. Run `.\.venv\Scripts\python.exe -m unittest test_limits test_breaker` and `.\.venv\Scripts\python.exe test_stack.py`. The latter starts five processes using an isolated temporary database. It checks authentication, budgets, RPM, blocked topics, PII, cache isolation, fallback, streaming tools, repair, refund idempotency, prompt promotion, evals, trace accounting, MCP ranking and 50 concurrent streams.

Windows, Python 3.13.5, localhost, one warmed gateway process, one burst of 50 fixture streams, nearest-rank percentiles, 50/50 successful.

| Measurement | Result |
|---|---:|
| End-to-end p50 | 292.80 ms |
| End-to-end p95 | 423.83 ms |
| Handler entry to provider dispatch p95 | 1.04 ms |
| Handler through settlement less awaited upstream time p95 | 8.37 ms |

The overhead measurement includes stream writes and settlement. It excludes client connection setup, pre-handler queueing, parsing and time awaiting the upstream iterator. It is a local diagnostic, not a deployed SLA. On the three scripted intent samples the fixture scored 2/3 on v1 and 3/3 on v2 for both provider labels. Those results verify the runner only.



## Render evaluation deployment

Create a Render Blueprint from render.yaml. Use restricted Gemini and Groq API keys with provider-side quotas. The generated ADMIN_TOKEN protects the console API. PORT selects hosted mode, serving the gateway, console and /refund on one origin with a separate worker process. The local multi-process launcher remains available without PORT.

Evaluation hooks allow unauthenticated team creation. Disable EVAL_HOOKS after judging. TOTAL_BUDGET_INR limits estimated spend across teams to ₹25 per database. The Blueprint links a private free PostgreSQL instance through DATABASE_URL. Verify /health returns storage=postgres. The initial switch starts a fresh database. Existing SQLite state is not imported. Free Render Postgres expires after 30 days. Export before expiry or migrate to another database. Set provider limits independently.

## Evaluation console

- Run demo in Overview creates two isolated teams, runs four synthetic prompts, samples the control arm for shadow comparisons, and calls the mock refund agent. Keys are revoked after use. This is a demonstration of routing, not a statistically significant experiment.
- Evaluations includes six-case and 24-case presets balanced across refund and other labels. Full runs make 96 calls before retries with the default two models and versions. EVAL_DELAY controls pacing in seconds (default 6.2). Check p95, correct counts, and sample indices of misses. Use fresh held-out cases for actual promotion decisions.
- Daily spend uses the same team_spend tool as the local server. Connect a stateless HTTP MCP client to /api/mcp with an Authorization Bearer admin token. This token grants admin privileges. Use only trusted clients. UTC yesterday is the default.
- For PostgreSQL regression testing, set TEST_DATABASE_URL to an empty disposable database and run test_stack.py. Never point tests at deployment data. The suite creates teams, orders and traces.


After deployment run python smoke.py https://YOUR-SERVICE.onrender.com live --paid to verify authentication, team creation, fallback in both directions and rate limiting. This sends two real model requests.
