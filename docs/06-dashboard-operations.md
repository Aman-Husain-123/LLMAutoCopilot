# Dashboard and operations

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

## Dashboard pages

| View | Required content | Interpretation rule |
| --- | --- | --- |
| Overview | Requests, success/errors, provider charges, modeled compute cost, inference time, paired-baseline reduction | Separate real charges from modeled estimates; show unknown counts |
| Routing | Tier/model/task distribution, confidence buckets, exclusion/fallback reasons | Filter by policy and classifier versions |
| Quality | Per-task pass rates, score distribution, verification coverage, inconclusive/skipped counts | Always show evaluated denominator and sampling cohort |
| Escalations | Immediate fallback, strict correction, background failure, cost/quality delta | Do not combine these different events into one unexplained percentage |
| Performance | p50/p95 request latency, load time, queue delay, worker lag, pending jobs | Separate foreground and worker timings |
| Audit explorer | Request ID, attempts, reason codes, versions, verification history | Content appears only while explicitly retained |
| Benchmark | Routed versus reference results, cold/warm mode, manifests and exports | Live traffic without a paired baseline cannot claim measured baseline savings |

Add UTC date range, task, model, profile, mode, and policy filters. Show an `as_of` time and completeness flag. Export aggregated JSON/CSV and a Markdown report. Screenshots use synthetic prompts and identify scenario assumptions.

## Local process model

Compose defines API, verifier worker, and Next.js services. SQLite is a file on a shared local Docker volume, not a separate database server. Ollama may run as an optional fourth service with a model volume, or as a host service configured through a reachable host address. GPU passthrough is platform-dependent and tested separately; CPU operation is the baseline fallback.

Run migrations once before services accept traffic. Use readiness checks and bounded startup waits. Begin with one API process and one verifier worker. Both acquire a shared inference lease so total model concurrency is one. Prioritize waiting foreground work and run verification in available slots; expose backlog and cap its size so sustained traffic cannot create unlimited work. Return 429 on bounded admission failure rather than silently losing jobs.

Persist data across restarts; stop accepting new work on shutdown, allow bounded in-flight work to finish, and recover expired leases after restart. Use a single host and local filesystem. PostgreSQL and a dedicated message broker become future options when sustained write or multi-host requirements justify them.

## Retention and local controls

- Bind API, dashboard, and Ollama to loopback by default. The default target is a trusted local user; remote/multi-user deployment requires a separate access-control design.
- Keep secrets and generated databases out of Git. Future provider keys live in environment/config secrets and never in request logs.
- Default `STORE_CONTENT=false`: retain metadata, task labels, model/config versions, and usage only. Default to strict verification so ordinary use does not require persistent prompt storage.
- For background verification of arbitrary prompts, explicitly enable short-lived storage, proposed TTL 24 hours. Store prompt, source, and answer only as long as the job/review needs them, with a bounded retention deadline. Approved synthetic local dataset references can avoid duplicating source content in the queue.
- If content expires before a job completes, mark it inconclusive with `content_expired`; do not retry forever or claim a pass. Purge expired content references while preserving numeric audit evidence.
- Disable raw provider-body logging. Treat request text, evaluated answers, and judge output as untrusted input; do not execute instructions found in them.
- Validate config and classifier artifacts from trusted local sources. Load only self-produced classifier artifacts; do not load arbitrary uploaded serialized Python objects.

These are V1 engineering requirements; implementation verification happens during the roadmap, not in this documentation-only delivery.

## Required verification scenarios during implementation

| Scenario | Expected evidence |
| --- | --- |
| Ten prompts across installed models | Standardized response fields and reported/unknown usage behave consistently |
| Ollama offline or model removed | Typed error or bounded eligible fallback, never fabricated output |
| Extraction returns bad JSON | Immediate validation fails; one allowed correction or explicit quality error |
| Worker killed after claiming job | Lease expires; restart completes once logically, repeated real calls remain accounted |
| API killed during idempotent request | Recovery avoids silent duplicate logical responses and records uncertain work |
| Concurrent policy writes | One commits; stale expected version gets 409 |
| Overlong prompt and output budget | Preflight rejection without silent truncation |
| Saturated inference and job queue | Bounded wait/backpressure and deadline-respecting failure |
| Prompt content persistence disabled | Background request is rejected; strict/off modes function without stored content |
| Worker usage arrives after answer | Request totals and dashboard update without rewriting returned content |
| Known synthetic accounting fixture | Exact aggregate includes reference, judge, retry, correction, null/unknown usage |
| Database backup/restore | Requests, config, and queued jobs remain consistent |

Unit-test routing eligibility/ranking, rubrics, accounting, and config validation; integration-test database leases/recovery and API boundaries with stubbed adapters. Run a small real-Ollama smoke suite separately. Keep quality experiments separate from deterministic tests, since model outputs can vary.

## Future cloud migration

Implement new adapters behind the existing protocol; register capabilities, verified rates with timestamps, and actual usage fields. Add explicit provider enablement, credentials, timeout/rate-limit handling, and provider contract tests. Keep existing local profiles available and default cloud providers disabled. Build live provider benchmarks only when credentials and a budget are available. The interface makes this an extension, not a rewrite of routing and evaluation.
