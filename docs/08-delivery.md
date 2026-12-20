# Implementation and verification record

The application uses Next.js for the console, FastAPI for the API, SQLite for audit and queue state, and a standalone Python verifier worker. It runs key-free through Ollama. The initial planning documents describe design goals. The README and this record describe the shipped implementation.

| Capability | Implementation |
| --- | --- |
| Provisioning | Three Qwen3 models, host instructions, and Compose configuration |
| Providers | Async Ollama registry and adapter, typed errors, token and timing normalization |
| Routing | Rules, optional trained logistic regression, configurable tier routes and model task allowlists, conservative preflight, fallback |
| Verification | Immediate validation, strict comparison and scoring, sampled durable jobs, separate correction, retries and lease recovery |
| Accounting | Foreground and worker calls, unknown usage visibility, local compute and modeled cost |
| Console | Overview, playground, request audit, registry, versioned policy, benchmark and feedback |
| Evaluation | 300 authored training examples, grouped splits, independent deterministic benchmark, live load generator |
| Feedback | Review via console/API, retention-aware export, offline training and promotion gates |

Cloud providers remain a later extension of the adapter interface. V1 stores all policy versions in SQLite and uses the seed YAML for the first policy. The packaged database initializer handles schema versions 1 and 2. Cost estimates currently use warm medians per model. Task eligibility comes from the versioned policy. The local judge supplies rubric evidence, and reference agreement measures consistency against that reference.

Strict extraction and classification compare valid normalized outputs. If only the reference output remains, the audit shows that it was format-checked and labels independent comparison as not applicable. This distinction keeps corrections from artificially raising the verification rate. Retention is disabled by default. Duplicate requests reuse retained content or receive an explicit response-unavailable status.

## Measurement scope

The training corpus consists of 30 authored prompt families with 10 variations per family. Each family belongs to exactly one split. The first classifier's 60-example test split measured 83.3% accuracy, 0.822 macro F1, 50% complex recall, and 16.7% under-routing. Treat scores as prototype evidence because the corpus is synthetic.

The benchmark generator supports 1–1,000 prompts across ten scenario families and scores answers against expected labels, values, and short answers. The final report records the model digests and configuration, completion counts, inference totals including background model calls, and quality against the chosen reference. Load testing measures service behavior separately from model quality.

Compose packaging is included. The execution host used for development has Ollama and Chromium and does not have a Docker engine.

## Measured pilot

The paired benchmark evaluated 50 held-out synthetic prompts per policy across extraction, classification, short grounded Q&A, and reasoning. It ran on an AMD EPYC CPU with 16 GB of VM memory and Ollama 0.40.6. The desktop and a small browser test run shared the host. The run used background verification configured for 10% sampling. Total inference time includes its actual verifier calls and retries. The interactive app defaults to strict mode, which can incur additional foreground calls. Pass rates were scored against deterministic expected answers.

| Policy | Total inference time | Exact task pass rate | Request errors |
| --- | ---: | ---: | ---: |
| Always run Qwen3 4B | 157.03 s | 58% | 0 |
| Rules-based routing | 82.72 s | 56% | 0 |
| Classifier routing | 113.31 s | 52% | 0 |

Rules-based routing reduced inference time by **47.3%** with a **2 percentage point** quality gap. It remains the default. The trained classifier reduced inference time by **27.8%** with a **6 percentage point** quality gap, exceeding the 5 point promotion threshold. The sample is small and grouped, and a 58% reference pass rate limits what this run says about absolute quality. The pilot does not establish a production SLA or paid-provider savings.

The [benchmark manifest](../evidence/benchmark.json) contains complete policy metadata, grouped uncertainty for the classifier comparison, and task-by-task results. The [classifier report](../evidence/classifier.json) shows the held-out confusion matrix and per-tier recall.

## Verification completed

| Check | Result |
| --- | --- |
| Clean Python dependency install and pytest | 18 passed, including provider errors, validation, idempotency, feedback, worker recovery, overload, and SQLite backup/restore |
| 500-request API load case | All 500 synthetic requests completed with a simulated provider and matched audit totals |
| Live HTTP load case | 20 real Ollama requests, concurrency two, all HTTP 200; p95 6.43 seconds in this run |
| Ollama smoke suite | 30 successful calls across three local models; see the [smoke evidence](../evidence/smoke.json) |
| Frontend | Production Next.js build and desktop/mobile Playwright scenarios passed |
| Docker | Docker Compose CLI accepted the configuration. Container execution requires a Docker engine. |

## OpenAI & V2 Enhancements

All features below are implemented, verified with `ruff`, `pytest` (**52 passed**), `tsc --noEmit`, and Docker Compose (`compose.openai.yaml`), and pushed to `main`:

| Feature | Summary |
| --- | --- |
| **Multi-provider routing & failover** | `MultiProvider` adapter + optional per-model `provider` field (`openai` / `ollama`) + `fallback_reason` on automatic failover |
| **Decoupled `judge_model` & adaptive sampling** | Separate judge model from reference model; adaptive sampling ramps up on policy warmup / failure spikes (`>= 10%`) and tapers down on stable routes |
| **Shadow-mode policy replay** | `POST /v1/shadow/replay` dry-runs any candidate policy against recent traffic (exposed in the Routing policy UI with a live diff table) |
| **Exact response caching** | Opt-in SHA-256 cache (`RESPONSE_CACHE_TTL_SECONDS`, includes `history`) returning `cache_hit: true` with zero provider calls |
| **Prometheus metrics** | `GET /metrics` exposition endpoint (`text/plain; version=0.0.4`) with counts, tokens, latency percentiles, and per-model breakdowns |
| **Security & FinOps guardrails** | `AUTOPILOT_API_KEY` (caller), `AUTOPILOT_ADMIN_KEY` (RBAC on `PUT /v1/routing-config`), `RATE_LIMIT_PER_MINUTE` (sliding window per key/IP), `DAILY_BUDGET_USD` (rolling 24h cap), and per-model token pricing (`estimated_token_cost_usd` across mixed policy versions) |
| **Background purge & read-only stats** | `db.purge()` moved from `GET /v1/stats` to a periodic 60s task in `autopilot/worker.py` |
| **Streaming SSE** | `POST /v1/completions/stream` emits `routing`, `delta`, and `done` events over `text/event-stream` |
| **Multi-turn memory** | Optional `history` turns forwarded to providers **and** `judge_messages()`; wired into **Test chatbot** |
| **Multimodal image input** | Up to 4 base64 data URLs (`png`, `jpeg`, `webp`, `gif`) mapped to OpenAI `input_image` (`detail: "low"` for lower token usage), 8 MiB cap on image requests, and **Attach image** previews in **Test chatbot** |
| **UI & CI** | Framer Motion + glassmorphism cyber-aurora redesign (Light/Dark + responsive), **Test chatbot** (defaults to `verification off`), CSV/JSON export, copy actions, latency trend chart, request search, and GitHub Actions CI (`ruff`, `pytest`, `typecheck`, `next build`, Playwright E2E) |

### Measured OpenAI Benchmark (`evidence/benchmark.openai.json`)

50 held-out synthetic prompt pairs across `classification`, `extraction`, `qa`, and `reasoning` against `gpt-6.3-astra` (0 errors across all 150 runs):

| Policy | Total inference time | Exact pass rate | p95 latency | Time reduction | Quality gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Always run `gpt-6.3-astra` | 85.28 s | **100%** | 2.21 s | — | — |
| **Static routing (`rules-v1`)** | **46.70 s** | **94%** | **1.52 s** | **-45.2%** | -6 pp |
| **ML routing** | **67.60 s** | **100%** | 2.45 s | **-20.7%** | **0.0 pp** |
