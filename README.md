# InferenceOS

**One front door for all your AI inference.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-1F5436.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10+-4E9A68)](https://www.python.org/)
[![Next.js: 16.4](https://img.shields.io/badge/Next.js-16.4-0D120E)](https://nextjs.org/)
[![Storage: SQLite WAL](https://img.shields.io/badge/Storage-SQLite%20WAL-849456)](https://www.sqlite.org/wal.html)

**InferenceOS is a hardware-aware AI inference router that intelligently balances local computing resources with optional cloud providers.**

---

## The Problem InferenceOS Solves

Running AI locally gives you privacy and control without paying for every API request. But large models and demanding tasks can consume your laptop's memory, overheat your GPU, freeze your system, or drain your battery.

Cloud AI services like Gemini and Groq offer free access, but their rate limits and quotas can interrupt your workflow.

**InferenceOS brings both worlds together through one intelligent inference gateway.**

It checks your laptop's available memory, GPU capacity, slot availability, and power state before deciding where a request should go. Smaller tasks can run locally, while heavier tasks or unavailable local services can be routed to eligible cloud providers.

> **Free-tier & quota notice:** Cloud backups are **100% optional** and are not guaranteed to be always free or always available. Free-tier quotas can run out and vary by provider terms. You can disable cloud routing entirely by leaving API keys unset, or enforce `free_only: true` to block paid and unknown-pricing models fail-closed.

---

## One Front Door for All Your AI Inference

| Layer | Role |
| --- | --- |
| **Local AI** | Use your own hardware (`llama.cpp` / `llama-server`) when VRAM, slots, and AC power allow. |
| **Cloud AI** | Optionally route to eligible providers (Groq, Gemini, OpenRouter `:free`, Inception Labs Mercury promotional trial grant) when local inference isn't suitable. |
| **InferenceOS Router** | Hardware-aware decisions · Provider health · Pre-first-token-only failover · SQLite WAL observability |
| **Ingress** | One OpenAI-compatible API (`http://127.0.0.1:8787/v1`) with `X-InferenceOS-*` routing headers. |

---

## Quickstart (`v0.1.0` — Local-First, Zero Docker/Redis Required)

### 1. Install
```powershell
pip install -e ".[gpu]"
```
*(Omit `[gpu]` on non-NVIDIA systems — telemetry degrades gracefully.)*

### 2. Inspect Hardware, Probe & Boot
```powershell
# Check NVML/VRAM, AC power, llama-server, SQLite WAL, and optional env vars
inferenceos doctor

# Probe a local llama-server or any OpenAI-compatible endpoint
# Tests streaming, sequential/parallel tool calls, TTFT/TPOT, and rate-limit headers (missing = unknown)
inferenceos probe http://127.0.0.1:9931/v1 --write-yaml inferenceos.yaml

# Quick check (max_tokens=8, skips tool calls) to spare tight daily free-tier quotas (e.g. OpenRouter :free)
inferenceos probe https://openrouter.ai/api/v1 --api-key-env OPENROUTER_API_KEY --quick

# Start the local OpenAI-compatible gateway on http://127.0.0.1:8787
inferenceos up
```

### 3. IDE & Coding Agent Configs (Copy & Paste)

**Cline** (OpenAI Compatible provider):
```json
{ "baseUrl": "http://127.0.0.1:8787/v1", "apiKey": "local", "modelId": "auto" }
```

**Continue** (`~/.continue/config.yaml`):
```yaml
models:
  - { name: InferenceOS, provider: openai, apiBase: http://127.0.0.1:8787/v1, apiKey: local, model: auto }
```

**OpenCode** (`opencode.json`):
```json
{ "provider": { "inferenceos": { "npm": "@ai-sdk/openai-compatible", "options": { "baseURL": "http://127.0.0.1:8787/v1", "apiKey": "local" }, "models": { "auto": {} } } } }
```

### 4. Call via the OpenAI Python SDK
```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8787/v1",
    api_key="local",  # No cloud key required for local routing
)

response = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Explain SQLite WAL mode concisely."}],
)

print(response.choices[0].message.content)
```

---

## Architecture

```
Client / Agent (OpenAI SDK /v1)
        │
        ▼
FastAPI Gateway (raw StreamingResponse SSE passthrough)
        │
        ▼
Pure Hardware & Quota Guard — evaluate_route()
  • M_weights + M_kv_cache + M_runtime + M_safety <= free_vram - reserved_leases
  • AC power check (psutil) & llama-server /slots availability
  • free_only: true guard & rolling quota / Retry-After cooldowns
        │
   ┌────┴──────────────────────┐
   ▼                           ▼
Local llama.cpp         Optional Cloud Fallbacks
(127.0.0.1:9931/v1)     (Groq · Gemini · OpenRouter :free · vLLM)
        │
        ▼
SQLite WAL Request Traces + X-InferenceOS-* Headers
```

### Honest Failover Semantics
- Failover runs **only before the first token is streamed** (`429` honoring `Retry-After`, `502`, `503`, `504`, connect errors, local OOM).
- If an upstream stream drops **after** tokens have started, InferenceOS emits an explicit structured `mid_stream_disconnect` error—it never fakes mid-stream continuation.
- Preserves `tool_call_id`, `tool_name`, and validates JSON arguments across fallbacks.

---

## Configuration

- Copy `inferenceos.example.yaml` → `inferenceos.yaml` and `.env.example` → `.env`.
- Cloud keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `INCEPTION_API_KEY`) are **optional** and referenced by environment variable name only—never written to YAML or exposed to the frontend.
- Inception Labs Mercury offers a one-time promotional trial token grant (100M tokens), not a recurring free tier.
- **Storage:** SQLite WAL (`./inferenceos.db`) is default. PostgreSQL (`asyncpg`) and Redis are optional extras (`pip install -e ".[postgres,redis]"`).

---

## Frontend Dashboard (Optional)

```powershell
cd apps/web
npm install
npm run dev
```
Open `http://localhost:3000` for the homepage and live SQLite WAL trace dashboard (`/chat` preserves the interactive chat console).

---

## Testing & Verification (Offline, Zero API Keys)

```powershell
# Run full backend + chaos benchmark + real OpenAI SDK test suite
$env:PYTHONPATH="services/api;."
py -m pytest services/api/tests -v

# Frontend lint & production build
cd apps/web
npm run lint
npm run build
```

---

## License

Licensed under the Apache 2.0 License. See [LICENSE](LICENSE) for details.
