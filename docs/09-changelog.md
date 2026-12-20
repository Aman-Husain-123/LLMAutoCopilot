# Complete Engineering Changelog, Loopholes Fixed & Performance Gains

This document records every feature shipped, loophole/bug closed, and performance or cost improvement made to **LLM Cost Autopilot** from the initial commit (`4568f9c`) through `78088ee`.

---

## 1. Loopholes & Bugs Found and Fixed

| Area | Loophole / Bug | Impact Before | Fix & Commit |
| --- | --- | --- | --- |
| **Reasoning token truncation** | OpenAI shares `max_output_tokens` between reasoning tokens and final answer text; `Test chatbot` hardcoded `512` and the API capped at `2048`. | Harder `reasoning` prompts failed with generic `502 OpenAI returned an incomplete or invalid text response.` | Added explicit `incomplete_details.reason == "max_output_tokens"` error message, raised API ceiling `2048 → 8192`, added `max tokens` selector (`256`–`8192`), and auto-bumped `reasoning` to `4096` (`759bc48`, `fea842c`). |
| **Judge reasoning truncation** | `Service.verify()` hardcoded `128` output tokens for the judge even on reasoning reference models (`gpt-6.3-astra`). | Rubric judge calls could fail silently or return `inconclusive`. | Auto-bumped `judge_tokens` to `1024` when `reasoning_effort` is enabled (`a6f1c67`). |
| **Stale `/health/ready` probe** | Caching `provider.installed()` initially affected `/health/ready` too. | Readiness could report `"ok"` for up to 60s after an outage or removed model. | `/health/ready` now calls `service.installed(force=True)` (`827853f`). |
| **Stale registry cache on failure** | A failed refresh left old cached entries in memory until TTL expiry. | Subsequent `/v1/models` calls could briefly report `"online": true`. | Failed refreshes immediately clear `_installed_cache` and `_installed_expires` (`a6f1c67`). |
| **Malformed `Origin` crash** | `new URL(origin)` in Next.js proxy wasn't wrapped in `try/catch`. | Invalid `Origin` header could throw an unhandled `500`. | Caught parsing errors and returned `403` cleanly (`a6f1c67`). |
| **Single-turn blind spot in verification** | Multi-turn `history` was forwarded to models, but `judge_messages()` omitted `history`. | Judge rejected valid contextual answers (e.g. `"what is my name?"`) as hallucinated (`Neither candidate met the verification rubric.`). | Included `history` in `judge_messages()` and instructed the evaluator to treat it as valid context (`aa5fd3f`). |
| **Cache key collision across chats** | Exact response cache initially keyed on `prompt` without `history`. | Two different conversations asking the same follow-up could collide. | Included `history` inside `_cache_key()` SHA-256 hash (`d6f7fb3`). |
| **Idempotency response mismatch** | `cache_hit: false` was attached *after* `db.finish()`, so idempotent replays lacked the field. | `first.json() != replay.json()`. | Set `response["cache_hit"] = False` *before* persisting in `db.finish()` (`e429dc4`). |
| **Mixed-version cost stats disappearing** | `/v1/stats` only computed `estimated_token_cost_usd` when `len(versions_used) == 1`. | Updating a routing policy caused aggregate cost estimates to return `null`. | Added `models_by_version` lookup in `summarize_attempts()` so every attempt uses its own policy version's pricing (`c4f560d`). |
| **OpenAI benchmark warmup 400** | `scripts/benchmark.py` sent `max_output_tokens=8` on warmup. | OpenAI Responses API requires `>= 16`, crashing benchmarks with HTTP `400`. | Raised warmup budget to `16` (`64` for reasoning models) (`943e813`). |
| **High image token consumption** | `input_image` omitted `"detail"`, defaulting to high-res tiling; `Test chatbot` defaulted to `strict verify` (3 LLM calls per turn). | Image uploads consumed excessive tokens and blew past `1024` output budget. | Added `"detail": "low"` on OpenAI `input_image` parts, defaulted **Test chatbot** to `verification off`, and auto-bumped image responses to `>= 2048` tokens (`3aa443b`). |
| **SSRF risk on image URLs** | External URLs in `images` could trigger upstream fetches. | Potential SSRF via untrusted image URLs. | Restricted `images` to base64 `data:image/(png|jpeg|jpg|webp|gif);base64,` URLs (`70d77eb`). |
| **Local `web/node_modules/.bin` empty** | `tsc` wasn't executable locally in Windows PowerShell. | `npm run typecheck` failed locally. | Reinstalled cleanly via `npm --prefix web ci` (0 vulnerabilities). |
| **Self-preference verification bias** | Reference model always acted as its own judge. | Skewed quality scores. | Added optional decoupled `judge_model` on `Policy` (`6946987`). |
| **Single-key / unauthenticated exposure** | No auth, RBAC, or per-caller rate limiting. | Any caller could edit policies or drain OpenAI credits if deployed publicly. | Added `AUTOPILOT_API_KEY` (`c4f560d`), `AUTOPILOT_ADMIN_KEY` RBAC (`a26f70a`), and `RATE_LIMIT_PER_MINUTE` (`930a64e`). |

---

## 2. Performance, Latency & Cost Improvements

| Improvement | Mechanism | Measured / Expected Impact |
| --- | --- | --- |
| **Lighter model tiers** | Added `gpt-5.4-nano` and `gpt-5.4-mini` ahead of `gpt-6-luna` / `gpt-6.2-sol` / `gpt-6.3-astra` in `config/routing.openai.yaml` (`2117419`). | Basic short prompts dropped to `~1.9 s` and `~30 in / 27 out` tokens on `gpt-5.4-nano`. |
| **Smarter `rules-v1` routing** | Prompts `< 150` chars with `0` complexity keywords, `< 2` constraints, and `<= 4` options route to `simple` even for `reasoning`, `creative`, or `summarization` (`2117419`). | Avoids needlessly calling `gpt-6.3-astra` on short everyday questions. |
| **Multi-slot concurrency** | Replaced hardcoded single slot (`VALUES (1,?,?)`) with `1..MAX_CONCURRENCY` (default `8` for OpenAI, `1` for Ollama) (`c4f560d`, `827853f`). | Eliminates head-of-line serialization across concurrent cloud requests while still protecting single local GPUs. |
| **Model registry TTL cache** | Lock-protected monotonic cache for `provider.installed()` (`MODELS_CACHE_TTL_SECONDS=60`) (`c4f560d`). | Removes a redundant 4s-timeout `GET /models` network call from every completion. |
| **Exact response caching** | Opt-in SHA-256 `response_cache` table (`RESPONSE_CACHE_TTL_SECONDS`) (`e429dc4`). | Repeated deterministic non-background prompts return in milliseconds with `0` LLM calls and `$0` cost. |
| **Read-only `/v1/stats`** | Moved `db.purge()` out of `GET /v1/stats` into a periodic 60s task in `autopilot/worker.py` (`4a15e10`). | Eliminates `BEGIN IMMEDIATE` write-lock contention on dashboard/stats reads. |
| **Adaptive sampling** | `adaptive_sampling` ramps verification up on new policy warmup / failure spikes (`>= 10%`) and tapers down on stable routes (`6946987`). | Cuts background verification overhead on proven routes without sacrificing safety after changes. |
| **Low-detail image encoding** | Sends `"detail": "low"` on OpenAI `input_image` parts (`3aa443b`). | Slashes image input tokens drastically while preserving visual understanding. |
| **Default `off` in Test chatbot** | Switched default mode from `strict` → `off` (`3aa443b`). | Avoids 2 extra flagship verification calls (`reference` + `judge`) on every casual test turn. |
| **GPU-accelerated animations** | Pure CSS `transform`/`opacity` animations + Framer Motion with `prefers-reduced-motion` (`2111dce`, `e6fa7e1`). | Smooth 60fps transitions without layout thrashing. |

### Measured Benchmark Improvements (OpenAI, `evidence/benchmark.openai.json`)

50 held-out synthetic prompt pairs across `classification`, `extraction`, `qa`, and `reasoning` against `gpt-6.3-astra` (0 errors across all 150 runs):

| Policy | Total Inference Time | Exact Pass Rate | p95 Latency | Time Reduction | Quality Gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Always run `gpt-6.3-astra` | `85.28 s` | **100%** | `2.21 s` | — | — |
| **Static routing (`rules-v1`)** | **`46.70 s`** | **94%** | **`1.52 s`** | **-45.2%** | `-6 pp` |
| **ML routing** | **`67.60 s`** | **100%** | `2.45 s` | **-20.7%** (95% CI `[10.0%, 32.4%]`) | **`0.0 pp`** |

---

## 3. Complete Feature & Commit Log

- `4568f9c` — Initial commit
- `7ec8f8d` — Full app, Docker Compose (OpenAI + Ollama), dark/light theme, and comprehensive README
- `ccef0aa` — CSV export (`autopilot-audit.csv`) in Request log + copy ID/response buttons in audit drawer
- `37edb35` — GitHub Actions CI (`ruff`, `pytest`, `typecheck`, `next build`)
- `d01f5b8` — Per-model token cost accounting (`input_usd_per_million`, `output_usd_per_million`, `estimated_token_cost_usd`)
- `f78e141` — Recent latency trend bar chart (Overview) + live text search (Request log)
- `a3806b1` — **Test chatbot** view with starter chips & expandable behind-the-scenes inspector
- `759bc48` — Larger reasoning token budget + actionable `max_output_tokens` incomplete error message
- `fea842c` — Raised `max_output_tokens` limit `2048 → 8192` and auto-bumped reasoning to `4096`
- `2117419` — Added `gpt-5.4-nano` and `gpt-5.4-mini`; short prompts routed to `simple`
- `333fe35` — Full responsive UI overhaul (tablet, mobile, small phone breakpoints)
- `02b86ee` — Updated README with new models, Test chatbot, cost tracking, CI, and responsive UI
- `c4f560d` — `MAX_CONCURRENCY`, `MODELS_CACHE_TTL_SECONDS`, multi-version cost stats, `AUTOPILOT_API_KEY`
- `827853f` — Bypass cache on `/health/ready`, aligned `compose.yaml`, added parallel slot test
- `a6f1c67` — Clear stale cache on failure, bump reasoning judge budget to `1024`, guard malformed `Origin`
- `2111dce` — CSS animations, aurora glow, hover lifts, radar pulse, live pipeline trace
- `e6fa7e1` — Full Framer Motion + Glassmorphism + Cyber-Aurora UI redesign (`layoutId` pill, `AnimatePresence`)
- `6946987` — Decoupled `judge_model` and `adaptive_sampling`
- `196474b` — `MultiProvider` routing adapter, per-model `provider`, and `fallback_reason`
- `0cb9f39` — Shadow-mode policy comparison (`POST /v1/shadow/replay`)
- `e429dc4` — Opt-in exact response cache (`RESPONSE_CACHE_TTL_SECONDS`, `cache_hit`)
- `bff5f25` — Prometheus `/metrics` exposition endpoint
- `e00f4fe` — Exposed shadow replay diff table, `cache_hit`, `judge_model`, adaptive sampling, `provider`, and `/metrics` in UI & README
- `943e813` — Fixed OpenAI benchmark warmup budget, added 50-prompt OpenAI evidence (`evidence/benchmark.openai.json`), kept `Full-Story-720p.mp4` + PDF
- `48f516d` — Documented OpenAI benchmark results and PDF/video links in README
- `4a15e10` — Moved `db.purge()` to periodic 60s worker task + added `DAILY_BUDGET_USD` cap
- `f00b460` — Added Playwright E2E job to GitHub Actions CI + `DAILY_BUDGET_USD` in Compose
- `a26f70a` — Added `AUTOPILOT_ADMIN_KEY` RBAC separating caller and policy-admin access
- `a37548d` — Added SSE streaming endpoint (`POST /v1/completions/stream`)
- `d6f7fb3` — Added multi-turn conversation memory (`history`) to API, cache key, and Test chatbot
- `aa5fd3f` — Included `history` in `judge_messages()` for multi-turn verification
- `930a64e` — Added per-key sliding-window rate limiting (`RATE_LIMIT_PER_MINUTE`)
- `70d77eb` — Added multimodal image input support (`images`, OpenAI `input_image`, Test chatbot upload)
- `3aa443b` — Added `"detail": "low"` on OpenAI images and defaulted Test chatbot to `verification off`
- `78088ee` — Updated `docs/08-delivery.md` and `README.md` with all V2 enhancements

---

## 4. Test Suite Growth

- **Start:** `33 passed`
- **Now:** **`52 passed`** (`ruff check` clean, `tsc --noEmit` clean, Docker Compose healthy)
- **Added tests cover:** token cost accounting (single & mixed policy versions), `rules-v1` short-prompt routing, `installed()` cache reuse & failure invalidation, `AUTOPILOT_API_KEY` auth, `AUTOPILOT_ADMIN_KEY` RBAC, `RATE_LIMIT_PER_MINUTE` per-tenant windows, `DAILY_BUDGET_USD` cap, parallel `MAX_CONCURRENCY` slots, reasoning judge budget (`1024`), decoupled `judge_model` & adaptive sampling, `MultiProvider` failover, shadow replay, response cache hits, Prometheus `/metrics`, SSE streaming, multi-turn `history`, and multimodal `images` validation/forwarding.
