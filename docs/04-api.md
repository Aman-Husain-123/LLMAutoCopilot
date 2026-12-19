# API contract

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

`/v1/completions` is a project-specific prompt API, not a promise of drop-in compatibility with another provider's completion schema. V1 responses are non-streaming JSON.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| POST | /v1/completions | Route and answer a prompt |
| GET | /v1/models | Installed/configured models, digest, eligibility, reference role |
| GET | /v1/requests/{request_id} | Returned answer metadata and current verification/correction status |
| GET | /v1/stats | Aggregates filtered by UTC range, task, and policy version |
| GET | /v1/routing-config | Current resolved config and version |
| PUT | /v1/routing-config | Atomically validate and replace policy with expected-version check |
| POST | /v1/feedback | Record a reviewed task/routing label linked to a request |
| GET | /health/live | Process liveness without inference |
| GET | /health/ready | Database/config readiness and selected-profile model availability |

## Completion request

```json
{
  "prompt": "Extract the city: I live in Paris.",
  "task_type": "extraction",
  "required_fields": ["city"],
  "verification_mode": "background",
  "max_output_tokens": 128,
  "timeout_seconds": 120
}
```

Send `Content-Type: application/json` and optional `Idempotency-Key`. Required fields: nonempty `prompt`, enumerated `task_type`. Defaults: strict mode, 256 output tokens, 120-second end-to-end deadline. The explicit background example above requires opted-in short-lived content storage. Proposed bounds: 64 KiB UTF-8 request body, 1–2048 output tokens, and 1–300 seconds timeout, further constrained by the active profile. Validate positive integers strictly. Context eligibility is checked separately from byte limits.

Task types: `extraction`, `classification`, `qa`, `summarization`, `reasoning`, `creative`. Extraction requires unique `required_fields` and returns a JSON object whose values are strings or null. Classification requires `labels` and returns exactly one allowed label. Task source text is supplied in the prompt in V1; task rubrics must distinguish instructions from quoted source. Unsupported combinations return 422. Callers cannot select arbitrary provider URLs or bypass the registry.

Idempotency keys are retained for a proposed 24 hours. The same key and normalized payload return the original terminal response while response content remains available; a changed payload returns 409. If content was never retained or has expired, return 409 with `response_not_retained`, the original request ID, and available metadata; never silently recompute. An in-flight duplicate returns 409 with `request_in_progress` and the request ID. Retrieving an idempotent response does not resample verification or incur another model call. Capture crash recovery for incomplete requests in integration tests.

## Illustrative completion response

Values are examples, not benchmark measurements. `content` contains serialized JSON for extraction and text for other tasks. Optional modeled costs are omitted here because no calibrated profile exists.

```json
{
  "request_id": "req_example_001",
  "answer_id": "ans_example_001",
  "content": "{\"city\":\"Paris\"}",
  "model": {"provider": "ollama", "id": "qwen3:0.6b"},
  "routing": {
    "tier": "simple",
    "confidence": 0.91,
    "classifier_version": "classifier-v1",
    "policy_version": 1,
    "ranking_basis": "static_uncalibrated",
    "reasons": ["task_eligible", "simple_tier_preference"],
    "fallback_used": false
  },
  "usage": {"input_tokens": 32, "output_tokens": 8, "status": "reported"},
  "latency_ms": 1100,
  "accounting": {"provider_charge_usd": 0, "modeled_cost_usd": null},
  "verification": {"status": "pending", "mode": "background", "sampled": true}
}
```

Response `usage` totals all answer/correction calls completed before return. Later reference and judge usage appears in the request-detail endpoint and stats, with an `as_of` timestamp and `accounting_complete` flag. Detail records preserve per-attempt usage; never attribute worker usage to the answer model alone. Missing usage makes the aggregate incomplete rather than treating the unknown portion as zero.

## Verification modes and status

| Mode | Response behavior | Later behavior |
| --- | --- | --- |
| background | Return after answer and immediate checks | Sampled job runs later; caller polls request detail |
| strict | Wait for required verification within deadline | Return verified/corrected answer, or a typed failure |
| off | Run immediate task checks only | Mark verification skipped; include reason |

Public verification states: `pending`, `running`, `passed`, `failed`, `inconclusive`, `skipped`, `not_applicable`. They are separate from internal queue states. Exhausted worker failures yield `inconclusive` with a reason; they do not count as quality failures or passes. Unsampled requests are `skipped` with `not_sampled` reason.

If retention policy prevents persistent background input storage, reject `background` with 422 and suggest `strict` or `off`. Strict processing may use ephemeral content in memory. Background mode is available only when the user has enabled short-lived content storage or supplied a supported persistent local dataset reference.

Request detail includes `returned_answer_id`, `verification`, and optional `corrected_answer_id`. The latter is a separately retrieved candidate, never a silent replacement. Once content retention expires, IDs and metadata remain but content retrieval indicates expiration. Strict mode returns `quality_unverified` on inconclusive verification, `quality_failed` on failed validation/correction, or a deadline error if its budget is exhausted.

## Errors

```json
{
  "error": {
    "code": "no_eligible_model",
    "message": "No installed model satisfies the task and context budget.",
    "request_id": "req_example_002",
    "retryable": false
  }
}
```

| HTTP | Examples |
| --- | --- |
| 400 | Malformed JSON |
| 404 | Unknown request ID |
| 409 | Config version conflict, idempotency conflict, request in progress |
| 413 | Byte-size limit exceeded |
| 422 | Invalid task fields, context too large, quality failed/unverified, unsupported retention/mode combination |
| 429 | Inference/queue capacity exhausted, with Retry-After |
| 502 | Malformed provider output after allowed fallback |
| 503 | Ollama/model/database unavailable, no eligible installed model |
| 504 | End-to-end deadline exhausted |

Use one shared deadline across queue wait, answer, checks, fallback, and strict verification. Do not restart the full timeout at each attempt. A background job has its own captured deadline and retry budget.

## Config and feedback writes

`PUT /v1/routing-config` accepts `expected_version` and a complete `config` object matching the architecture contract. A successful response returns a new immutable version and resolved configuration; an error leaves the old policy active. Runtime config updates do not download models or execute code.

`POST /v1/feedback` accepts `request_id`, proposed tier or minimum capable model, reviewer identity, and reason. Validation checks that referenced models/tasks exist. V1 is a trusted local-user application; reviewer identity is an audit label rather than a multi-user authentication guarantee. Training exports require explicit approved status.

Stats return counts, denominators, currency/unit labels, time range, unknown-usage counts, quality coverage, policy version, and `accounting_complete`. Requests, inference attempts, and verification jobs have different denominators and must remain separate.
