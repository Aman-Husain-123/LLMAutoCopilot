# LLM Cost Autopilot

**Route every LLM prompt to the cheapest capable model, verify response quality, audit every inference attempt, and measure real cost vs. quality trade-offs.**

LLM Cost Autopilot is a full-stack routing and observability console built with **Next.js 16**, **FastAPI**, **SQLite (WAL mode)**, **scikit-learn**, and a pluggable async provider adapter supporting both **OpenAI (Responses API)** and **local Ollama models (Qwen3)**.

---

## Table of Contents

- [Why This Project Exists](#why-this-project-exists)
- [What It Does](#what-it-does)
- [Architecture](#architecture)
- [How It Works](#how-it-works)
  - [1. Complexity Classification & Routing](#1-complexity-classification--routing)
  - [2. Task Types & Structured Outputs](#2-task-types--structured-outputs)
  - [3. Verification Modes](#3-verification-modes)
  - [4. Accounting & Audit Trail](#4-accounting--audit-trail)
  - [5. Versioned Policy Management](#5-versioned-policy-management)
  - [6. Feedback, Offline Training & Promotion Gates](#6-feedback-offline-training--promotion-gates)
- [Database Schema (SQLite)](#database-schema-sqlite)
- [Tech Stack](#tech-stack)
- [Quick Start: Docker (Recommended)](#quick-start-docker-recommended)
  - [Option A: OpenAI API Key](#option-a-openai-api-key)
  - [Option B: Local Ollama (No API Key)](#option-b-local-ollama-no-api-key)
- [Quick Start: Local Development](#quick-start-local-development)
- [Environment Configuration](#environment-configuration)
- [Routing Policies](#routing-policies)
- [API Reference](#api-reference)
- [Dashboard Views](#dashboard-views)
- [Testing, Linting & Benchmarking](#testing-linting--benchmarking)
- [Measured Pilot Benchmark](#measured-pilot-benchmark)
- [Project Structure](#project-structure)
- [Privacy, Security & Limitations](#privacy-security--limitations)
- [Documentation Links](#documentation-links)

---

## Why This Project Exists

Sending every request to the largest, most expensive frontier model wastes compute, latency, and API budget — simple extractions and classifications rarely need a flagship reasoning model. On the other hand, blindly routing everything to a tiny model silently hurts accuracy and breaks downstream schemas.

**LLM Cost Autopilot** solves this by treating routing as an **auditable, verifiable engineering system**:

1. **Right-size inference:** Match each prompt to the lowest-cost eligible model based on task type, complexity tier, context budget, and availability.
2. **Never trust blind routing:** Validate output schemas immediately, optionally retry on a stronger model, and verify quality in `strict` mode (inline) or `background` mode (sampled worker).
3. **Measure everything:** Record *every* inference call — primary answers, retries, reference calls, and judge calls — separately so cost/time savings are honest and never hide verification overhead.
4. **Gate ML upgrades safely:** Support offline logistic-regression routing models trained on grouped splits and reviewed feedback, only promoting a candidate when it passes explicit quality and latency gates.

---

## What It Does

| Capability | Description |
| --- | --- |
| **Dual LLM Providers** | Switch seamlessly between **OpenAI** (Responses API with structured outputs & `reasoning_effort`) and **Ollama** (local Qwen3 models, zero API cost). |
| **Complexity Routing** | Routes requests into `simple`, `moderate`, or `complex` tiers using `rules-v1` (default) or an optional trained `scikit-learn` classifier (`data/classifier.joblib`). |
| **Eligibility & Preflight** | Enforces model availability, per-task allowlists, conservative byte-based context budgets, and one-step upward fallback on invalid format. |
| **Quality Verification** | Supports `strict` (inline check/correction before return), `background` (sampled durable worker queue), and `off` (format checks only). |
| **Complete Audit Trail** | Tracks every request, routing decision, exclusion reason, policy version, individual model attempt, token count, and timing in SQLite. |
| **Versioned Policy Editor** | View, edit, validate, and roll back routing policies atomically with optimistic concurrency (`expected_version`). |
| **Interactive Console** | Responsive Next.js dashboard (desktop, tablet, mobile) with **Test chatbot**, Overview + latency trend chart, Playground, searchable Request log + CSV/JSON export, Model Registry, Policy Editor, Benchmarks, and **Dark / Light theme toggle** (persisted in `localStorage`). |
| **Per-Model Cost Estimates** | Optional `input_usd_per_million` and `output_usd_per_million` pricing per model to compute `estimated_token_cost_usd` on `/v1/stats`, `/v1/requests/{id}`, and the audit UI. |
| **CI & Evaluation Suite** | GitHub Actions CI (`ruff`, `pytest`, `typecheck`, `next build`), smoke tests, 300-example grouped training corpus, deterministic synthetic benchmarks (1–1,000 prompts), calibration, feedback export, and live load testing. |

---

## Architecture

```mermaid
flowchart LR
  User["Browser / API Client"] --> Web["Next.js Console (:3000)"]
  Web -->|"/api/v1/* proxy"| API["FastAPI Service (:8000)"]
  User -->|"Direct HTTP"| API

  API --> Router["Router & Preflight\n(routing.py)"]
  API --> Service["Orchestrator\n(service.py)"]
  Service --> Provider["Provider Adapter\n(provider.py)"]
  Provider --> OpenAI["OpenAI Responses API"]
  Provider --> Ollama["Ollama Local Server (:11434)"]

  Service <--> DB[("SQLite (WAL)\npolicies / requests / attempts\njobs / feedback / slots / retained_inputs")]
  Worker["Verifier Worker\n(worker.py)"] <--> DB
  Worker --> Provider
```

**Runtime components:**
- **`autopilot/api.py`** — FastAPI HTTP server exposing `/v1/*` and `/health/*` endpoints.
- **`autopilot/worker.py`** — Standalone background process polling `jobs` every `0.5s` to run sampled verification and correction jobs.
- **`web/`** — Next.js 16 (React 19, TypeScript) dashboard that proxies all API requests through `/api/[...path]/route.ts`, keeping API keys strictly server-side.
- **SQLite** — Embedded relational store shared by API and worker in `WAL` mode with foreign keys enabled.

---

## How It Works

### 1. Complexity Classification & Routing

Implemented in [`autopilot/routing.py`](autopilot/routing.py):

1. **Feature extraction:** Computes prompt length, word count, domain complexity keywords (`derive`, `tradeoffs`, `prove`, `optimize`, `conflicting`, `multi-step`, `reconcile`), constraint terms (`must`, `only`, `exactly`, `without`, `include`, `exclude`, `each`, `at least`), digit count, option count (`required_fields` / `labels`), and newline count.
2. **Tier classification:**
   - **If `data/classifier.joblib` exists:** Runs the trained `scikit-learn` pipeline (`predict_proba`). If confidence `< minimum_confidence` (default `0.65`), routes conservatively **one tier higher** (`low_confidence_conservative_route`).
   - **Otherwise (`rules-v1` default):**
     - `simple` — short prompts (`length < 150`, `0` complexity keywords, `< 2` constraint terms, `<= 4` options) route to `simple` even for `reasoning`, `creative`, or `summarization`
     - `complex` — task is `reasoning` or `creative`, ≥ 2 complexity keywords, or ≥ 5 constraint terms
     - `moderate` — task is `summarization`, length > 550 chars, ≥ 2 constraint terms, or > 4 options
     - `simple` — everything else
3. **Eligibility filtering:** Iterates through `policy.routes[effective_tier]` and excludes models that are disabled/unavailable, do not allow the `task_type`, or fail the conservative context budget check:
   `128 + sum(32 + len(content_bytes)) + max_output_tokens <= model.context`
4. **Candidate ranking:**
   - If all eligible candidates have calibrated `estimated_seconds`, sorts by `(estimated_seconds, rank)` (`ranking_basis: "calibrated"`).
   - Otherwise uses the configured tier order (`ranking_basis: "static_uncalibrated"`).
5. **Fallback:** If the primary model returns a malformed format, the service can retry once with a stronger eligible model.

### 2. Task Types & Structured Outputs

Implemented in [`autopilot/quality.py`](autopilot/quality.py):

| Task type | Required options | Output contract |
| --- | --- | --- |
| `extraction` | `required_fields` (unique strings, max 30) | Strict JSON object with exactly those keys (values: `string` or `null`) |
| `classification` | `labels` (unique strings, max 30) | Strict JSON object `{"label": "<one of labels>"}` |
| `qa` | none | Grounded plain text answer |
| `summarization` | none | Faithful summary text |
| `reasoning` | none | Reasoning and final answer text |
| `creative` | none | Creative text satisfying prompt instructions |

Both OpenAI (`text.format.type: "json_schema"`, `strict: true`) and Ollama (`format: schema`) receive the generated JSON Schema for `extraction` and `classification`.

### 3. Verification Modes

| Mode | Inline behavior | Later behavior | Requires `STORE_CONTENT=true`? |
| --- | --- | --- | --- |
| **`strict`** *(default)* | Validates output and runs reference/judge check inside the request deadline; returns verified/corrected answer or typed error (`422` / `504`). | None | No (uses ephemeral memory) |
| **`background`** | Returns answer immediately after format checks; persists a sampled verification job with `sample_rate` (default `0.10`). | Worker executes verification later; poll `GET /v1/requests/{id}` for status and optional separate `correction`. | **Yes** (returns `422` if disabled) |
| **`off`** | Runs immediate format validation only. | Marked `skipped` (`reason: "verification_off"`). | No |

**How verification checks work:**
- **`extraction` & `classification`:** Compare normalized JSON / casefolded label against the reference model output.
- **`qa`, `summarization`, `reasoning`, `creative`:** Run a rubric-based judge returning `{"answer_score": 1..5, "reference_score": 1..5}` against `judge_threshold` (default `4`). A critical error caps the score at `2`.
- **Public verification states:** `pending`, `running`, `passed`, `failed`, `inconclusive`, `skipped`, `not_applicable`. Exhausted worker retries become `inconclusive` (never silently counted as pass or fail).

### 4. Accounting & Audit Trail

Every single model call is stored as a row in `attempts` with `model`, `provider`, `purpose`, `status`, `input_tokens`, `output_tokens`, `inference_ms`, `load_ms`, and `provider_ms`.

- Response `accounting` includes all foreground calls completed before returning.
- `GET /v1/requests/{id}` and `GET /v1/stats` include **both foreground and background worker calls**, plus an `as_of` timestamp and `complete` boolean flag.
- Local Ollama requests record `provider_charge_usd: 0`. Cloud OpenAI requests record `provider_charge_usd: null` (token counts are tracked; billed dollars are not fetched from OpenAI).
- Optional `input_usd_per_million` and `output_usd_per_million` fields on each model compute `estimated_token_cost_usd` in `/v1/stats`, `/v1/requests/{id}`, and the audit/chatbot UI.
- Optional `device_hour_usd` in the routing policy enables modeled local compute cost estimates.

### 5. Versioned Policy Management

Policies are seeded once into **new** SQLite databases from `ROUTING_CONFIG_PATH` (auto-selected by `LLM_PROVIDER` when blank). Every update via `PUT /v1/routing-config` validates the full policy and checks `expected_version`, inserting a new immutable version row (`version + 1`) or returning `409 policy_conflict`.

### 6. Feedback, Offline Training & Promotion Gates

1. Record human feedback via `POST /v1/feedback` (`suggested_tier` or `minimum_model`, `reviewer`, `reason`, `approved: true`).
2. Export approved labels (only while prompts are retained): `python -m scripts.export_feedback`.
3. Train a candidate classifier on the 300-example grouped corpus (+ optional feedback): `python -m scripts.train --feedback data/reviewed.jsonl`.
4. Evaluate with `python -m scripts.benchmark --count 50`.
5. Run `python -m scripts.promote` — activates the candidate **only** if recorded quality and latency gates pass.

---

## Database Schema (SQLite)

Implemented in [`autopilot/db.py`](autopilot/db.py) using Python's built-in `sqlite3`, `PRAGMA journal_mode=WAL`, and `PRAGMA foreign_keys=ON`.

| Table | Purpose |
| --- | --- |
| `policies` | Immutable versioned routing policy JSON blobs (`version`, `config`, `created`). |
| `requests` | One row per request: idempotency key, fingerprint, task, mode, policy version, status, deadline, tier, model, latency, response JSON, optional retained content/expiry. |
| `attempts` | One row per LLM inference call: request FK, provider, model, digest, purpose, status, token counts, and durations. |
| `jobs` | Durable background verification queue with leases (`owner`, `lease`, `tries`, `available`, `state`, `result`, `correction`). |
| `feedback` | Human review labels linked to requests. |
| `slots` | Concurrency slot leases for backpressure / overload protection. |
| `retained_inputs` | Short-lived retained prompt payloads when `STORE_CONTENT=true` (purged automatically when `expires <= now`). |

**Database file locations:**
- **Docker (OpenAI):** `/app/data/autopilot.db` inside named volume `openai-state`.
- **Docker (Ollama):** `/app/data/autopilot.db` inside named volume `state`.
- **Local dev:** `DATABASE_PATH` from `.env` (e.g., `data/autopilot-openai.db` or `data/autopilot.db`).

---

## Tech Stack

- **Frontend:** Next.js `16.5.3`, React `19.2.7`, TypeScript `5.9.3`, `lucide-react`, plain CSS variables with Dark/Light theme support
- **Backend:** Python `3.11+` (Docker: `python:3.12-slim`), FastAPI, Uvicorn, Pydantic v2, `httpx`, `python-dotenv`, `PyYAML`
- **Database:** SQLite 3 (WAL mode)
- **ML:** `scikit-learn`, `joblib`, `pandas`
- **Providers:** OpenAI Responses API / Ollama local HTTP API
- **Testing & Quality:** `pytest`, `ruff`, `tsc --noEmit`, Playwright (`@playwright/test`)
- **Containers:** Docker Compose (`compose.openai.yaml` and `compose.yaml`)

---

## Quick Start: Docker (Recommended)

### Option A: OpenAI API Key

1. Copy `.env.example` to `.env` and add your key (never commit `.env` or expose it in `web/`):

   ```dotenv
   LLM_PROVIDER=openai
   OPENAI_API_KEY=your-api-key
   OPENAI_BASE_URL=https://api.openai.com/v1
   DATABASE_PATH=data/autopilot-openai.db
   ROUTING_CONFIG_PATH=config/routing.openai.yaml
   STORE_CONTENT=false
   ```

2. Build and start the API, worker, and dashboard (no Ollama needed):

   ```bash
   docker compose -f compose.openai.yaml up --build -d
   ```

3. Open the app:
   - **Dashboard:** http://127.0.0.1:3000
   - **OpenAPI Docs:** http://127.0.0.1:8000/docs
   - **Readiness Check:** http://127.0.0.1:8000/health/ready

4. Stop the stack:

   ```bash
   docker compose -f compose.openai.yaml down
   ```

> **Windows tip:** If `docker` is not found in an existing PowerShell window, add Docker Desktop's `bin` folder to your session `PATH`:
> ```powershell
> $env:PATH = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin;$env:PATH"
> ```

### Option B: Local Ollama (No API Key)

```bash
docker compose up --build -d
```

This starts `ollama`, pulls `qwen3:0.6b`, `qwen3:1.7b`, and `qwen3:4b` on first run via `model-init`, and starts `api`, `worker`, and `web`. Models are stored in a separate Docker volume (`model-data`).

---

## Quick Start: Local Development

**Prerequisites:** Python 3.11+, Node.js 22+, and (for local inference) [Ollama](https://ollama.com/download).

1. **Install dependencies:**

   *macOS / Linux:*
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements-dev.txt
   cp .env.example .env
   npm --prefix web ci
   ```

   *Windows PowerShell:*
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements-dev.txt
   Copy-Item .env.example .env
   npm --prefix web ci
   ```

2. *(Ollama mode only)* Pull the local models:

   ```bash
   ollama pull qwen3:0.6b
   ollama pull qwen3:1.7b
   ollama pull qwen3:4b
   ```

3. **Run the 3 services in separate terminals** (activate `.venv` in the first two):

   ```bash
   # Terminal 1: API
   python -m uvicorn autopilot.api:app --host 127.0.0.1 --port 8000

   # Terminal 2: Background verifier worker
   python -m autopilot.worker

   # Terminal 3: Next.js dashboard
   npm --prefix web run dev -- --hostname 127.0.0.1
   ```

---

## Environment Configuration

All variables are read from `.env` by the backend (`autopilot/settings.py`).

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_PROVIDER` | `ollama` | `ollama` (local) or `openai` (cloud). |
| `OPENAI_API_KEY` | *(empty)* | Required when `LLM_PROVIDER=openai`. Backend only. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Custom endpoints must support `/models` and `/responses`. |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama server URL. |
| `DATABASE_PATH` | `data/autopilot.db` | SQLite database file path. Use separate files when switching providers. |
| `ROUTING_CONFIG_PATH` | *(auto)* | Blank selects `config/routing.yaml` or `config/routing.openai.yaml` based on provider. Seeds **new databases only**. |
| `CLASSIFIER_PATH` | `data/classifier.joblib` | Optional trained `scikit-learn` classifier artifact. Missing file uses `rules-v1`. |
| `STORE_CONTENT` | `false` | Set `true` to retain prompts temporarily and enable `background` verification mode. |
| `CONTENT_TTL_SECONDS` | `86400` | Retention TTL in seconds (default: 24 hours). |
| `MAX_QUEUE` | `64` | Maximum queued capacity before returning `429`. |
| `MAX_CONCURRENCY` | `1` (`ollama`) / `8` (`openai`) | Max concurrent inference slots shared by API and worker. |
| `MODELS_CACHE_TTL_SECONDS` | `60` | TTL cache for provider `/models` registry lookups (`0` disables caching). |
| `RESPONSE_CACHE_TTL_SECONDS` | `0` | Exact-match response cache TTL in seconds (`0` disables caching; skips provider calls on repeated non-background prompts). |
| `DAILY_BUDGET_USD` | *(empty)* | Optional rolling 24h spend cap in USD based on per-model token pricing (`429 budget_exceeded`). |
| `RATE_LIMIT_PER_MINUTE` | `0` | Optional sliding-window rate limit per caller key/IP per minute (`0` disables; `429 rate_limited`). |
| `AUTOPILOT_API_KEY` | *(empty)* | Optional API key protecting `/v1/*` routes (`Authorization: Bearer` or `X-API-Key`). Forwarded server-side by the Next.js proxy. |
| `AUTOPILOT_ADMIN_KEY` | *(empty)* | Optional admin API key required for `PUT /v1/routing-config` (separates policy admin from caller keys). |

---

## Routing Policies

### OpenAI (`config/routing.openai.yaml`)

| Model | Rank | Context | `reasoning_effort` | Role |
| --- | ---: | ---: | --- | --- |
| `gpt-5.4-nano` | 1 | 32,768 | *(default)* | Ultra-fast lightweight candidate (`simple`) |
| `gpt-5.4-mini` | 2 | 32,768 | *(default)* | Fast low-cost candidate (`simple`, `moderate`) |
| `gpt-6-luna` | 3 | 32,768 | `none` | Fast GPT-6 candidate (`simple`, `moderate`) |
| `gpt-6.2-sol` | 4 | 32,768 | `low` | Mid-tier candidate (`simple`, `moderate`) |
| `gpt-6.3-astra` | 5 | 32,768 | `low` | **Reference model** (`simple`, `moderate`, `complex`) |

### Local Ollama (`config/routing.yaml`)

| Model | Rank | Context | Role |
| --- | ---: | ---: | --- |
| `qwen3:0.6b` | 1 | 4,096 | Fast candidate (`simple`) |
| `qwen3:1.7b` | 2 | 4,096 | Mid-tier candidate (`simple`, `moderate`) |
| `qwen3:4b` | 3 | 4,096 | **Reference model** (`simple`, `moderate`, `complex`) |

Adjust model IDs to match models your account/host has access to. Remember that **OpenAI's `max_output_tokens` budget includes reasoning tokens** (app max: `8192`).

---

## API Reference

> Interactive OpenAPI docs are available at http://127.0.0.1:8000/docs.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Liveness probe (no inference). |
| `GET` | `/health/ready` | Checks DB readiness and live provider model availability (bypasses registry cache). |
| `GET` | `/metrics` | Prometheus `text/plain; version=0.0.4` metrics exposition for Grafana/Datadog. |
| `POST` | `/v1/completions` | Route and answer a prompt. Supports `Idempotency-Key`, multi-turn `history`, base64 `images` (`detail: "low"`), exact cache hits (`cache_hit`), and failover (`fallback_reason`). |
| `POST` | `/v1/completions/stream` | Stream a completion over Server-Sent Events (`routing`, `delta`, `done`, `error`). |
| `POST` | `/v1/shadow/replay` | Dry-run compare a candidate policy against recent requests (zero extra LLM calls). |
| `GET` | `/v1/models` | List configured models, availability, digests, context limits, and reference flag. |
| `GET` | `/v1/requests` | Filterable request list (`limit`, `task`, `version`, `model`, `mode`, `start`, `end`). |
| `GET` | `/v1/requests/{id}` | Full request audit trail, per-attempt usage, verification result, and separate correction. |
| `GET` | `/v1/stats` | Aggregated metrics, token/timing accounting, quality breakdowns, p50/p95 latency. |
| `GET` | `/v1/routing-config` | Active routing policy and version. |
| `PUT` | `/v1/routing-config` | Atomically validate and replace policy (`expected_version` check). |
| `GET` | `/v1/routing-config/versions` | Historical policy versions (last 100). |
| `POST` | `/v1/feedback` | Submit a human review label linked to a request. |
| `GET` | `/v1/feedback` | List recorded feedback (`?approved=true` to filter approved labels). |
| `GET` | `/v1/benchmark` | Return `reports/benchmark.json` (falling back to `evidence/benchmark.json`). |

### Example `POST /v1/completions`

```bash
curl -s http://127.0.0.1:8000/v1/completions \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "Invoice #4821 from Acme Corp dated 2026-12-01 for $240.00 due net-30.",
    "task_type": "extraction",
    "required_fields": ["invoice_number", "vendor", "amount"],
    "verification_mode": "strict",
    "max_output_tokens": 256,
    "timeout_seconds": 120
  }'
```

### Error Codes

| HTTP | Meaning |
| --- | --- |
| `400` | Malformed JSON |
| `404` | Unknown request ID |
| `409` | Policy version conflict, idempotency conflict, or request still in progress |
| `413` | Request body exceeds 64 KiB |
| `422` | Validation error, unsupported `background` mode with `STORE_CONTENT=false`, or strict quality failure |
| `429` | Queue/capacity exhausted or upstream rate limit (`Retry-After: 3`) |
| `502` | Malformed/incomplete provider response |
| `503` | Provider auth error, provider/DB unavailable, or no eligible model |
| `504` | End-to-end deadline exhausted |

---

## Dashboard Views

Available at **http://127.0.0.1:3000** (fully responsive across desktop, tablet, and mobile, with a **Dark / Light theme toggle** in the top bar that remembers your choice and respects system preference):

1. **Overview** — Total requests, inference time, verification pass rate, p95/p50 latency, model distribution, quality checks by mode, clickable **Recent latency trend** bar chart, benchmark summary strip, and recent requests.
2. **Test chatbot** — Chat-style testing interface with starter prompt chips, inline task/verification/`max tokens` (`256`–`8192`) controls, live pipeline step animation, per-reply metric pills (model, tier, latency, tokens, estimated cost, `cache hit`, verification, `fallback` + reason), and an expandable **Behind the scenes** routing/attempts inspector.
3. **Playground** — Send structured prompts across any task type and verification mode and inspect the routed model, reasons, latency, and output immediately.
4. **Request log** — Filter by task, model, mode, policy version, time range, or live text search (ID, model, task, tier, verification); click any request to open the audit drawer with copy buttons, per-attempt provider/usage, `judge_model`, adaptive sampling info, `fallback_reason`, and feedback form; export **CSV** (`autopilot-audit.csv`) or **JSON** (`autopilot-audit.json`).
5. **Models** — View availability/readiness, context budget, priority rank, measured estimate, digest, and allowed tasks.
6. **Routing policy** — Edit and save versioned routing policies (supports `judge_model`, `adaptive_sampling`, per-model `provider`, and token pricing) with optimistic locking (`expected_version`), **Shadow replay (dry run)** diff table, and prior version loading.
7. **Benchmarks** — Compare routing policies against the always-reference baseline using held-out evaluation reports.

---

## Testing, Linting & Benchmarking

```bash
# Static checks & unit tests (local .venv)
python -m ruff check autopilot scripts tests
python -m pytest -q

# Frontend typecheck & production build
npm --prefix web run typecheck
npm --prefix web run build

# End-to-end browser tests (requires running stack + STORE_CONTENT=true on an isolated test DB)
npm --prefix web run test:e2e
```

**Evaluation & ML workflow scripts** (note: running against OpenAI incurs API charges):

```bash
python -m scripts.smoke                          # 10 prompts per configured model
python -m scripts.train                          # Train candidate classifier on 300 grouped examples
python -m scripts.benchmark --count 50           # Paired rules vs. ML vs. always-reference benchmark
python -m scripts.load --count 20 --concurrency 2 # Live API load test (1–1,000 requests)
python -m scripts.calibrate                      # Print policy with measured model latency estimates
python -m scripts.export_feedback                # Export approved feedback labels (while retained)
python -m scripts.train --feedback data/reviewed.jsonl
python -m scripts.promote                        # Promote candidate only if recorded gates pass
```

---

## Measured Pilot Benchmarks

### OpenAI Responses API (`evidence/benchmark.openai.json`)

50 held-out synthetic prompt pairs across `classification`, `extraction`, `qa`, and `reasoning` against `gpt-6.3-astra` (warm start, 0 errors across all 150 runs):

| Policy | Total inference time | Exact pass rate | p95 latency | Request errors | Time reduction | Quality gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Always run `gpt-6.3-astra` | 85.28 s | **100%** | 2.21 s | 0 | — | — |
| **Static routing (`rules-v1`)** | **46.70 s** | **94%** | **1.52 s** | 0 | **-45.2%** | -6 pp |
| **ML routing** | **67.60 s** | **100%** | 2.45 s | 0 | **-20.7%** | **0.0 pp** |

*95% paired bootstrap intervals for ML routing: inference time reduction `[10.0%, 32.4%]`, quality gap `[0, 0]`.*

### Local Ollama Pilot (`evidence/benchmark.json`)

50 held-out synthetic prompts across extraction, classification, short grounded Q&A, and reasoning (AMD EPYC CPU, 16 GB RAM, Ollama 0.40.6, background sampling 10%):

| Policy | Total inference time | Exact task pass rate | Request errors | Time reduction | Quality gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Always run `qwen3:4b` | 157.03 s | 58% | 0 | — | — |
| **Rules-based routing** | **82.72 s** | **56%** | **0** | **-47.3%** | **-2 pp** |
| Classifier routing | 113.31 s | 52% | 0 | -27.8% | -6 pp |

Rules-based routing remains the default on local Ollama because the prototype classifier exceeded the 5 percentage point quality-gap promotion gate there.

---

## Project Structure

```text
PersonalProject/
├── .github/workflows/ci.yml # GitHub Actions CI (ruff, pytest, typecheck, next build)
├── autopilot/
│   ├── api.py             # FastAPI endpoints & middleware
│   ├── contracts.py       # Pydantic request/response & error contracts
│   ├── db.py              # SQLite schema, WAL connections, migrations, purge
│   ├── provider.py        # Async Ollama & OpenAI Responses adapters
│   ├── quality.py         # JSON Schemas, prompts, normalization, judge rubric
│   ├── routing.py         # Feature extraction, classifier/rules routing, eligibility
│   ├── service.py         # Core orchestration, retries, verification, accounting
│   ├── settings.py        # Environment loading & Policy validation
│   └── worker.py          # Standalone background verification worker
├── config/
│   ├── routing.yaml       # Default local Ollama routing policy
│   └── routing.openai.yaml# Default OpenAI routing policy
├── web/
│   ├── app/
│   │   ├── api/[...path]/ # Server-side proxy to FastAPI
│   │   ├── globals.css    # Light/dark theme tokens & responsive styles
│   │   ├── layout.tsx     # Metadata & pre-hydration theme script
│   │   └── page.tsx       # Dashboard UI & theme toggle
│   ├── tests/             # Playwright E2E tests
│   └── Dockerfile
├── scripts/               # smoke, train, benchmark, calibrate, load, promote, export_feedback
├── tests/                 # pytest suite (API, load, OpenAI adapter)
├── evidence/              # Recorded pilot benchmark, classifier & smoke artifacts
├── docs/                  # Design, API contract, evaluation & delivery docs
├── compose.yaml           # Docker Compose for local Ollama stack
├── compose.openai.yaml    # Docker Compose for OpenAI cloud stack
├── Dockerfile             # Backend Python 3.12 container image
├── .env.example           # Environment template
├── requirements.txt       # Runtime Python dependencies
└── requirements-dev.txt   # Runtime + dev/test dependencies (pytest, ruff)
```

---

## Privacy, Security & Limitations

- **API keys stay backend-only:** Never place `OPENAI_API_KEY` inside `web/` or any `NEXT_PUBLIC_*` variable.
- **No silent cloud storage:** OpenAI requests send `store: false` to the Responses API.
- **Minimal local retention:** `STORE_CONTENT` defaults to `false`. When enabled, retained prompts expire automatically after `CONTENT_TTL_SECONDS` (default 24h).
- **Safe error messages:** Upstream provider response bodies are never forwarded to clients so prompts or credentials cannot leak.
- **Intended scope:** Built for a trusted local or single-host team deployment. Auth (`AUTOPILOT_API_KEY`), admin RBAC (`AUTOPILOT_ADMIN_KEY`), per-key rate limiting (`RATE_LIMIT_PER_MINUTE`), and daily spend caps (`DAILY_BUDGET_USD`) are all available via `.env` and should be enabled before exposing ports publicly.
- **Cost accounting:** Cloud `provider_charge_usd` is intentionally `null` because billed dollars are not calculated from static pricing tables.

---

## Documentation Links

- [`docs/LLM-Cost-Autopilot-Complete-Documentation.pdf`](docs/LLM-Cost-Autopilot-Complete-Documentation.pdf) — Complete documentation PDF
- [`docs/LLM-Cost-Autopilot-Full-Story-720p.mp4`](docs/LLM-Cost-Autopilot-Full-Story-720p.mp4) — 720p full-story walkthrough video
- [`docs/01-features.md`](docs/01-features.md) — Feature overview
- [`docs/02-local-setup.md`](docs/02-local-setup.md) — Local setup guide
- [`docs/03-architecture.md`](docs/03-architecture.md) — Architecture design
- [`docs/04-api.md`](docs/04-api.md) — Detailed API contract & verification semantics
- [`docs/05-evaluation.md`](docs/05-evaluation.md) — Evaluation plan & metrics
- [`docs/06-dashboard-operations.md`](docs/06-dashboard-operations.md) — Dashboard operations
- [`docs/07-roadmap.md`](docs/07-roadmap.md) — Roadmap
- [`docs/08-delivery.md`](docs/08-delivery.md) — Delivery & verification record
- [`docs/09-changelog.md`](docs/09-changelog.md) — Complete changelog, loopholes fixed & performance gains
