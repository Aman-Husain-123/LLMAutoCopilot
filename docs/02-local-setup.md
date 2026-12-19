# Local models and setup

> This document describes the original design. See the [delivery record](08-delivery.md) and [README](../README.md) for current behavior and setup.

## Default model strategy

Use distinct sizes from the Qwen3 family to keep the initial comparison understandable. The [Ollama model library](https://ollama.com/library/qwen3) lists 0.6B, 1.7B, 4B, and 8B variants. The publisher's [Qwen3-0.6B model card](https://huggingface.co/Qwen/Qwen3-0.6B) identifies its Apache-2.0 license; record the exact license and artifact for every additional variant before redistribution. Local/open-weight availability does not remove individual license obligations.

The following profiles are proposed starting points, not tested hardware guarantees. Choose the largest profile that fits with headroom after a smoke test. Model file size alone does not determine runtime memory: context, KV cache, quantization, and simultaneous residency matter.

| Profile | Simple candidate | Moderate candidate | Reference candidate | Intended use |
| --- | --- | --- | --- | --- |
| Small / CPU-first | qwen3:0.6b | qwen3:1.7b | qwen3:4b | Lower-memory development; sequential inference |
| Standard | qwen3:1.7b | qwen3:4b | qwen3:8b | Better reference candidate if hardware permits |
| Minimal | One model that fits | Same model | Same model | Adapter/API development only; cannot validate multi-model routing savings |

A profile is valid only after measuring successful execution, peak memory, and per-task quality. The reference must pass the selected task's rubric before it can serve as a useful comparison. If no model passes, report that workload as unsupported. CPU-only operation may be slow; begin with ten prompts, not the full load test.

## Prerequisites you can run before application development

1. Install Ollama from its [official download page](https://ollama.com/download). Confirm hardware compatibility using the linked [local FAQ](https://docs.ollama.com/faq).
2. Start the local Ollama service using the installer or `ollama serve` if it is not already running.
3. Download the small profile, one command at a time:

```bash
ollama pull qwen3:0.6b
ollama pull qwen3:1.7b
ollama pull qwen3:4b
ollama list
```

4. Test a local call:

```bash
curl http://localhost:11434/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3:0.6b","messages":[{"role":"user","content":"Extract the city: I live in Paris. Return only the city."}],"stream":false,"think":false,"options":{"temperature":0,"num_ctx":4096,"num_predict":128}}'
```

The request uses Ollama's native [chat API](https://docs.ollama.com/api/chat). Validate supported settings against the installed Ollama version. Non-thinking mode is the proposed baseline; keep it consistent across candidate and reference calls and record it in the benchmark manifest. Do not assume a seed or temperature zero guarantees identical runs.

5. Record Ollama version, model digest, quantization, operating system, CPU/GPU, RAM/VRAM, context settings, and time to first successful call. Inspect loaded models with `GET /api/ps`, documented in [running model inspection](https://docs.ollama.com/api/ps).
6. Repeat for the other installed candidates. Start with inference concurrency one across API and worker; test warm and cold model loads separately.

After downloads and dependency installation, local inference and evaluation should work without network access. Bind Ollama to loopback for the host setup. Inside Compose, use service names such as `http://ollama:11434`; `localhost` inside the API container points to the API container itself.

## Proposed application settings

See the repository's `.env.example` for active environment variables. The YAML and versioned policy control the model profile and verification sampling.

```dotenv
APP_ENV=local
OLLAMA_BASE_URL=http://localhost:11434
DATABASE_PATH=data/autopilot.db
MODEL_PROFILE=small
ROUTING_CONFIG_PATH=./config/routing.yaml
VERIFY_SAMPLE_RATE=0.10
INFERENCE_TIMEOUT_SECONDS=120
INFERENCE_CONCURRENCY=1
STORE_CONTENT=false
ALLOW_CLOUD_PROVIDERS=false
```

The environment sample rate seeds the initial policy; subsequent versioned config updates become authoritative. Fail startup on unknown/contradictory settings. Save the resolved policy in every run manifest.

## Start the application

Follow the [README](../README.md) to run the API, verifier, and Next.js dashboard.

## Troubleshooting decisions

| Symptom | Action |
| --- | --- |
| Connection refused | Check the service and configured host; inspect container networking |
| Model missing | Pull the exact configured local tag; do not silently substitute another model |
| Out of memory | Lower context, unload other models, use a smaller profile, and keep concurrency one |
| Very slow response | Separate cold load from decode time; reduce bounded output length and benchmark again |
| Every route selects the reference | Inspect confidence, eligibility gates, calibration, and configuration reasons |
| No meaningful savings | Include worker overhead and model swaps; a small machine may favor a different policy |
