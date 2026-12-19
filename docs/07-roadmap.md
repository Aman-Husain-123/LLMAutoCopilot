# Implementation roadmap

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

These phases preserve the original build order. The local application is implemented, and the [delivery record](08-delivery.md) tracks which checks ran and where the initial evaluation is limited.

## Phase 0 — Scope and local readiness (before Day 1)

- [x] Document requirements, architecture, API, evaluation, dashboard, and build order.
- [ ] Record available CPU/GPU, RAM/VRAM, disk, and operating system.
- [ ] Choose a profile and install/download Ollama models using the setup guide.
- [ ] Measure a real call on every candidate; lower the profile if needed.
- [ ] Select strict verification by default and decide whether to opt into content retention for background demos.

Exit: at least two distinct models run successfully and one is a plausible reference for the selected tasks. A one-model profile permits plumbing work but does not meet the multi-model routing release gate.

## Phase 1 — Unified local interface (Days 1–3)

1. Create Python package, locked dependencies, lint configuration, `.gitignore`, `.env.example`, and typed settings.
2. Define request/response models, adapter protocol, model registry, and typed errors.
3. Implement the Ollama adapter with shared HTTP client, timeout budget, normalized usage/timings, and model discovery.
4. Add SQLite schema/migrations for requests, answers, attempts, model snapshots, and config versions.
5. Run the same ten smoke prompts on each model and save metadata with exact runtime/digests.

Exit: real local calls produce consistent objects, missing models/timeouts are handled, and all calls are auditable. Deliverables: adapter, registry, migrations, smoke script and report.

## Phase 2 — Routing and classifier (Days 3–6)

1. Implement deterministic rules and task/context eligibility before training.
2. Add validated seed YAML, immutable policy snapshots, static candidate ordering, and a bounded fallback.
3. Author/review 240+ examples; create grouped train/validation/test splits and dataset documentation.
4. Implement feature extraction and logistic regression training; persist the entire fitted pipeline and manifest.
5. Evaluate against rules, inspect under-routing, tune confidence on validation, and choose a conservative fallback.
6. Calibrate per-model performance over input/output buckets; enable measured-cost ranking only when comparable data exists.

Exit: explainable routes work without a classifier and with the trained pipeline; frozen test metrics are saved. If the classifier misses the target, retain rules while improving data. Deliverables: training script, dataset/split manifests, routing/config modules, initial evaluation report.

## Phase 3 — Quality verification and feedback (Days 6–9)

1. Implement extraction/classification checks and source-grounded task rubrics.
2. Add job leases, retry policy, idempotent finalization, inference coordination, and restart recovery.
3. Implement sampled background verification and request-detail status polling.
4. Implement strict verification, one stronger answer attempt, and a total call/deadline budget.
5. Add retention enforcement, expired-content handling, and incomplete-accounting states.
6. Add feedback review/export; retrain offline and compare policies before manual promotion.

Exit: demonstrate a queued job surviving worker restart, a failed background answer remaining immutable, and strict mode returning a validated correction or explicit error. Deliverables: worker, rubrics, feedback path, recovery tests.

## Phase 4 — Dashboard and accounting (Days 9–11)

1. Build aggregation queries for traffic, inference time, quality coverage, and all attempt purposes.
2. Implement optional modeled local cost with explicit device-rate assumptions.
3. Build Streamlit views and filters from the dashboard specification.
4. Add paired baseline runner, structured exports, and report template.
5. Verify totals against a known synthetic fixture; expose incomplete worker accounting.

Exit: one request's totals reconcile across attempt records, detail API, aggregate stats, and dashboard. Deliverables: dashboard, accounting module, benchmark/report scripts.

## Phase 5 — API completion, packaging, and evidence (Days 11–13+)

The API skeleton begins in Phase 1. This phase completes the public contract and local release.

1. Finish completion/model/stats/config/feedback/health endpoints and generated API docs.
2. Add idempotency, capacity bounds, byte/context limits, version conflicts, and graceful shutdown.
3. Create Dockerfiles/Compose and test fresh setup, migrations, persistence, and restart.
4. Run deterministic checks and small real-model integration tests.
5. Run the independent paired benchmark at feasible scale, then a separate bounded load test.
6. Drain verification work, generate results with uncertainty, capture synthetic-data dashboard screenshots, and write the portfolio narrative from measured values.

Exit: a new local checkout can reproduce setup and a small benchmark without API keys; final claims link to their run manifests. Deliverables: runnable application, Compose, tests, benchmark artifacts, demo guide.

## First implementation session

The initial build validated the smallest vertical slice: settings → installed-model discovery → Ollama request → normalized response → persisted attempt → one completion endpoint. Run ten smoke prompts. Then add rules-based routing between two real models. The classifier and dashboard build on that vertical slice.

## Definition of done

- [ ] No provider key is needed for the complete local demo.
- [ ] At least two distinct local models participate in routing.
- [ ] Every route records why, which model/digest, and which policy/classifier versions.
- [ ] All inference purposes and uncertainty are included in accounting.
- [ ] Background jobs survive restart; strict/background behavior matches the API contract.
- [ ] Repeated idempotent requests do not create new logical completions.
- [ ] Policy changes are validated, atomic, versioned, and reversible.
- [ ] Training and benchmark datasets are separated with provenance and split manifests.
- [ ] Quality and savings reports disclose reference limitations, coverage, uncertainty, and hardware.
- [ ] A fresh-setup guide and benchmark command are tested once implemented.
- [ ] README status accurately describes implemented and pending functionality.

## Optional work after V1

Cloud adapters when keys become available; probability calibration; per-task capability learning; stronger independent judges; active-learning review queues; response caching with separate metrics; PostgreSQL/broker migration if scale requires it; streaming only after final-answer and verification semantics are designed.

Architectural references: [vLLM Semantic Router](https://github.com/vllm-project/semantic-router) and [LiteLLM](https://github.com/BerriAI/litellm). They are examples to study, not dependencies required for the local V1.
