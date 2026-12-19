# Architecture and data design

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

## System flow

```mermaid
flowchart TD
    C[Client] --> A[FastAPI validation and idempotency]
    A --> P[Versioned policy and complexity classifier]
    P --> R[Eligibility filtering and cost ranking]
    R --> O[Ollama adapter]
    O --> V[Immediate task validators]
    V --> D[(SQLite audit and job queue)]
    V --> C
    D --> W[Separate verifier worker]
    W --> O
    W --> Q[Rubric evaluator]
    Q --> D
    D --> S[Next.js console]
    Q --> F[Human-reviewed feedback]
    F --> T[Offline training and evaluation]
    T --> P
```

Strict requests wait for verification before their answer is finalized; the diagram shows the ordinary background path. Async HTTP clients avoid blocking the API event loop, but do not create extra inference capacity on one GPU.

## Repository layout

| Path | Responsibility |
| --- | --- |
| `autopilot/` | API, settings, provider adapter, routing, scoring, SQLite, and worker |
| `web/` | Next.js console, API proxy, and Playwright tests |
| `config/` | Seed model registry and initial policy |
| `scripts/` | Smoke, training, feedback export, calibration, benchmarks, and load tools |
| `tests/` | Routing, API, storage recovery, and accounting integration tests |
| `evidence/` | Reproducible example run evidence |
| `data/` and `reports/` | Generated local state and benchmark outputs |
| `compose.yaml` | Local service definitions |

## Provider boundary

Define an async `send_request(request, model_config) -> ModelResponse` protocol. The normalized request contains messages, output limit, response schema, deadline, temperature, and thinking settings. V1 accepts one user prompt and constructs messages internally.

`ModelResponse` contains provider/model/digest, answer text, finish reason, actual input/output counts when available, usage status, load/prompt/decode duration, total wall latency, and sanitized error information. Durations use milliseconds internally; normalize Ollama durations at the adapter boundary. Log returned token counts rather than approximations when supplied. A missing count is null with `usage_status=unknown`, never silently zero. Store internal thinking separately from the returned answer and avoid retaining it by default; account for compute even when content is omitted.

Adapter exceptions: unavailable model, context overflow, timeout, rate limit, malformed response, and transport failure. A bounded fallback may follow a model failure if the deadline allows. Failed calls with unknown usage retain an accounting uncertainty flag.

## Routing algorithm

1. Validate task type, payload size, required fields, output budget, and mode. Create or recover an idempotent request record.
2. Capture immutable policy, registry, classifier, rubric, and cost-profile versions.
3. Extract features from the full user request: character/word counts, estimated token length, instruction verbs, requested fields, constraint counts, task type, and TF-IDF features. Estimated length is only a routing hint.
4. Predict tier with a persisted scikit-learn pipeline. If absent, use rules. If confidence is low, move to a conservative candidate set. Confidence is a model score, not a calibrated correctness guarantee.
5. Filter by installed/enabled model, context budget including template overhead and reserved output, task/format eligibility, and availability. Record every exclusion reason. Use a model-specific tokenizer where available; otherwise use a conservative budget and reject uncertain near-limit inputs. Never silently truncate.
6. Rank eligible models by expected measured compute cost for comparable input/output buckets. Before calibration, use configured tier preference and report the estimate as unavailable. Parameter count is not a measured latency guarantee.
7. Acquire the shared inference slot and send the request. Apply deterministic task checks. On failure, permit one stronger eligible answer attempt within the remaining budget; log both attempts.
8. Persist the original/final answer metadata and, when sampled, a verification job in one transaction before returning success. Do not hold a database transaction across model inference.
9. Return routing reasons and verification status. Strict mode follows the verification path before returning its final answer.

On no eligible model, return a structured unavailable/unsupported error. Never quietly drop quality requirements to make a route possible.

## Durable verification

Use a database-backed queue and independent worker rather than relying on an in-process callback. FastAPI documents background tasks but points heavier separate work toward other execution arrangements; persistence and recovery are requirements of this design ([background tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/)).

Job states: `queued -> leased -> completed`, with `retry_wait` after transient failure and `dead` after three total attempts. Claim jobs in a short atomic transaction, set lease expiry/owner, and recover expired leases on restart. Use a unique `(request_id, rubric_version, reference_digest)` constraint to prevent duplicate logical results. External inference can still repeat after a crash; give each real attempt its own accounting row and make result finalization idempotent.

The reference answer and a task-specific evaluator produce pass/fail/inconclusive evidence. Extraction and classification prioritize expected labels and deterministic checks. Summaries use source-grounded rubrics and a structured local judge with an optional blinded human review. Reusing the reference model as judge creates bias; report it and validate against a human-reviewed subset.

Background failure can save a corrected candidate and flag future routing feedback. It cannot replace the answer the caller has already received. Strict failure can return a validated corrected answer before the response is sent. If correction still fails, return a quality error with the request ID. When the selected model is already the reference, use available task checks; mark comparison `not_applicable` instead of counting self-comparison as independent verification.

## Logical storage schema

All timestamps are UTC; IDs are opaque strings. Migrations define exact SQL types during implementation.

| Table | Main fields and constraints |
| --- | --- |
| requests | id, idempotency_key unique, request_fingerprint, task, mode, tier, confidence, classifier_version, policy_version, status, created_at, returned_answer_id, latency_ms |
| inference_attempts | id, request_id FK, verification_job_id nullable, purpose (answer/reference/judge/correction), model_id, digest, settings_json, status, token counts nullable, usage_status, durations, modeled_cost nullable, cost_profile_version |
| answers | id, request_id FK, attempt_id FK, content_ref nullable, redacted_preview nullable, content_retention_until |
| verification_jobs | id, request_id FK, rubric_version, reference_digest, state, attempts, lease_owner, lease_expires_at, next_attempt_at; logical uniqueness as above |
| verification_results | id, job_id unique FK, outcome, score nullable, pass_threshold, reason_codes, corrected_answer_id nullable, evaluator_version, completed_at |
| config_versions | version unique, validated_json, actor, created_at; immutable snapshots |
| model_snapshots | id, model_id, digest, runtime_version, quantization, capability_json, calibration_version |
| feedback | id, request_id FK, proposed_minimum_model, label, reviewer, review_status, dataset_version nullable |
| benchmark_runs | id, dataset_version, split_hash, manifest, results_location, started_at, completed_at |
| inference_leases | resource_id unique, owner, expires_at; shared API/worker inference limit |

Indexes cover request creation time/task, attempt request ID, jobs `(state,next_attempt_at)`, and feedback review status. Enable foreign keys, short transactions, busy timeout, and WAL on a local filesystem. WAL improves read/write concurrency but retains a single-writer constraint; it is not a multi-host database solution ([SQLite WAL](https://www.sqlite.org/wal.html)). Backups must capture a consistent database including WAL state through SQLite's backup facilities.

## Configuration contract

The following YAML is an illustrative seed policy, not an installed config file. The request captures the resolved database policy version; YAML seeds the first version only.

```yaml
schema_version: 1
profile: small
reference_model: qwen3:4b
routes:
  simple: [qwen3:0.6b, qwen3:1.7b, qwen3:4b]
  moderate: [qwen3:1.7b, qwen3:4b]
  complex: [qwen3:4b]
classifier:
  minimum_confidence: 0.65
  fallback: rules
verification:
  sample_rate: 0.10
  max_job_attempts: 3
  rubric_version: v1
limits:
  max_answer_attempts: 2
  max_reference_calls: 1
  max_judge_calls: 1
  inference_concurrency: 1
```

Validate all route references, task eligibility, thresholds, absence of fallback cycles, and resource bounds before committing. An admin update supplies the current expected version; concurrent stale updates fail. API and worker obtain snapshots from SQLite, so a config change reaches both processes. Each request/job continues with its captured snapshot.
