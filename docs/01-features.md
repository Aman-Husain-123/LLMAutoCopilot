# Features and acceptance criteria

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

## Product goal

For English text extraction, classification, grounded question answering, and summarization, choose the cheapest model that has demonstrated acceptable quality for that task. Treat complexity as one routing signal, not proof that a model can handle the request. Multi-step reasoning and creative writing are supported experimental workloads with human-reviewed rubrics.

Primary user: a developer running a local LLM application. Portfolio reviewer: someone who needs to reproduce the benchmark and understand the tradeoff between cost, latency, and quality.

## Step-wise feature list

| ID | Feature | User-visible behavior | Done when |
| --- | --- | --- | --- |
| F01 | Model registry | List available models, capabilities, configured context limit, measured performance, and reference role | Missing and disabled models are distinguishable; each run captures model digest and settings |
| F02 | Unified model interface | One request format and response structure across adapters | Ten shared smoke prompts work on every installed candidate; provider errors become typed errors |
| F03 | Rule-based routing | Get explainable routing before ML training | A deterministic policy selects among eligible installed models; reason codes are logged |
| F04 | Complexity dataset | Reproducible labeled examples across three tiers | At least 240 reviewed prompts with task, tier, group ID, provenance, and split |
| F05 | Trained classifier | Predict simple, moderate, or complex with confidence | Versioned training pipeline, held-out metrics, confusion matrix, and rule fallback exist |
| F06 | Eligibility and ranking | Pick a capable, available model within constraints | Context overflow and unsupported task formats are excluded; candidates rank by calibrated cost estimate |
| F07 | Immediate checks | Detect invalid extraction JSON or missing required fields | Validators run before returning; failed checks can trigger a bounded stronger-model retry |
| F08 | Background verification | Poll for quality evidence after receiving an answer | A durable job survives restart; status separates pending, passed, failed, inconclusive, and skipped |
| F09 | Strict quality mode | Wait for verification and return a corrected answer if needed | Deadline and call budgets apply; returned answer identity is explicit |
| F10 | Failure feedback | Review routing failures before retraining | Only approved labels enter a new dataset version; promotion requires evaluation and supports rollback |
| F11 | Audit trail | Inspect model, policy, attempts, timings, and verification | Every inference attempt, including failed retries and judge calls, has a purpose and usage status |
| F12 | Dashboard | Compare routed traffic with an always-reference baseline | Costs have units and provenance; sampled quality includes coverage and denominator |
| F13 | Live config | Update routes without redeploying | Invalid changes fail atomically; expected-version conflicts return 409 |
| F14 | Local packaging | Start independent API, worker, and dashboard processes | Shared database persists through restart and incomplete jobs recover |
| F15 | Reproducible report | Export evidence suitable for a portfolio | Same locked prompts/configs produce a report with limitations and no fabricated outcomes |

## Tier definitions

| Tier | Typical request | Important exception |
| --- | --- | --- |
| Simple | Extract a date from one sentence; classify sentiment; answer from one supplied paragraph | Strict output constraints or unfamiliar language can make a short prompt difficult |
| Moderate | Summarize a passage with several constraints; classify into many similar labels | Long context can exceed even a stronger model's configured capacity |
| Complex | Compare conflicting passages; solve multi-step reasoning; satisfy interacting creative constraints | A larger model is only a candidate reference, never automatic ground truth |

Labels describe the task's intended difficulty. Benchmark-derived capability eligibility separately records which models pass the task rubric. Human feedback can change the minimum eligible model without relabeling the prompt's complexity.

## Routing controls

- Allowlist task types, installed models, and response formats; apply input and output limits before inference.
- Rank eligible models by estimated local compute cost when calibrated; otherwise use an explicit static ordering labeled `uncalibrated`.
- Route low-confidence requests conservatively. Proposed starting confidence threshold: 0.65, tuned on validation data.
- For stronger-model fallback, allow at most one extra answer attempt in V1. No route cycles or silent prompt truncation.
- Do not send traffic to a cloud endpoint unless a later cloud adapter is explicitly configured and enabled.

## V1 boundaries

Text-only, non-streaming, single-user, single-host operation. No tool execution, agent workflows, browsing, RAG, image/audio input, fine-tuning, multi-tenant billing, or Kubernetes in V1. Response caching is deferred so that benchmark savings do not mix routing and cache effects. Request idempotency is included for safe client retries.

## Release targets

Proposed targets: classifier accuracy at least 0.80 and macro-F1 at least 0.75 on the untouched test split; quality pass rate no more than five percentage points below the always-reference policy on a paired benchmark. Under-routing and per-task quality must also be reported. These are engineering gates to evaluate, not claimed results. If a gate fails, publish the failure and keep the previous policy.
