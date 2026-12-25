# InferenceOS

**Observe. Optimize. Protect.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-1F5436.svg)](./LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10+-4E9A68)](https://www.python.org/)
[![Next.js: 16.4](https://img.shields.io/badge/Next.js-16.4-0D120E)](https://nextjs.org/)
[![Storage: SQLite WAL](https://img.shields.io/badge/Storage-SQLite%20WAL-849456)](https://www.sqlite.org/wal.html)

**A local-first, hardware-aware AI inference gateway that routes workloads across local and optional cloud models while explaining every routing and latency decision.**

<!-- Add your dark UI screenshot at docs/showcase.png and uncomment below -->
<!-- ![InferenceOS Local-First Hardware-Aware Router](docs/showcase.png) -->

---

## Why InferenceOS

Running models locally gives you privacy and zero per-token cost, but large prompts can exhaust VRAM, overheat a laptop GPU, freeze your editor, or drain battery. Cloud providers like Groq, Gemini, and OpenRouter offer fast fallback and free tiers, yet `429` rate limits and changing quotas interrupt coding agents mid-task.

Most gateways only report raw numbers like `12.1s` or `429`. **InferenceOS inspects your hardware before routing and turns every trace into an evidence-based diagnosis—with zero extra LLM calls:**

```text
$ inferenceos explain
Trace #482 · 12.10s total  (Cumulative TTFT: 8.00s)
Backend  : local/llama-server (127.0.0.1:9931) · status=success · cache=miss
Tokens   : 4,120 prompt / 318 completion
Stages   : route 3ms | queue 4,100ms | prefill 3,897ms | decode 4,100ms

Bottlenecks (evidence-based):
  [HIGH]   Slot saturation waited 4.1s for an open llama-server slot
           evidence: queue_wait_ms=4100, slots_busy=4, slots_total=4
           action  : Increase --parallel or enable cloud spillover on slot saturation.
  [MEDIUM] Possible cold prefill or upstream queue delay
           evidence: cache_status=miss, prefill_ms=3897
           action  : Keep active agent sessions pinned to a warm backend.
```

---

## Three Pillars

| Pillar | Scope |
| --- | --- |
| **Observe** | Real-time NVIDIA VRAM, AC/battery, and `llama-server` slot telemetry; SQLite WAL Flight Recorder traces; `doctor`, `probe`, and `explain` CLI; deterministic, evidence-based latency diagnostics. |
| **Optimize** | Hardware-aware `evaluate_route()`, slot scheduling, and pre-first-token cloud failover (`429`/`503`) across Groq, Gemini, OpenRouter (`:free`), Inception Labs Mercury, or any OpenAI-compatible API (**more cloud providers coming soon**). |
| **Protect** | Local-first VRAM OOM & battery guards, zero stored API keys in YAML/SQLite/frontend, fail-closed `free_only: true`, and `v0.2.0` Secret Firewall & Confidential Local Routing. |

> **Privacy & Free-Tier Notice:** InferenceOS runs locally on your own machine (`127.0.0.1:8787`)—no prompts or API keys are sent to an InferenceOS server. Cloud fallbacks are **100% optional**, and free-tier quotas vary by provider and can run out. Leave cloud keys unset for fully offline local routing, or set `free_only: true` to block paid or unknown-pricing models fail-closed.

---

## Quickstart (`v0.1.0` — Local-First, SQLite WAL Only)

No Docker, no Redis, and no external database required.

### 1. Clone & Install (Linux / macOS / Windows)
```bash
git clone https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS
pip install -e ".[gpu]"
```
*(Omit `[gpu]` on non-NVIDIA systems — telemetry degrades gracefully.)*

### 2. Inspect Hardware, Probe & Boot
```bash
# Check NVML/VRAM, AC power, llama-server, SQLite WAL, and optional env vars
inferenceos doctor

# Probe a local llama-server or any OpenAI-compatible endpoint
# Tests streaming, sequential/parallel tool calls, TTFT/TPOT, and rate-limit headers
inferenceos probe http://127.0.0.1:9931/v1 --write-yaml inferenceos.yaml

# Quick probe (max_tokens=8, skips tool calls) to spare tight daily free-tier quotas
inferenceos probe https://openrouter.ai/api/v1 --api-key-env OPENROUTER_API_KEY --quick

# Start the local OpenAI-compatible gateway on http://127.0.0.1:8787
inferenceos up

# Explain the latest request trace (mutually exclusive stage breakdown + evidence)
inferenceos explain
```

### 3. Connect Your Coding Agent (Copy & Paste)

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

## Architecture (`v0.1.0`)

```text
Client / Coding Agent (OpenAI SDK /v1)
        │
        ▼
FastAPI Gateway (raw StreamingResponse SSE passthrough)
        │
        ▼
Hardware & Quota Guard — evaluate_route()
  • M_weights + M_kv_cache + M_runtime + M_safety <= free_vram - reserved_leases
  • AC/battery check (psutil) & llama-server /slots availability
  • free_only: true guard & rolling quota / Retry-After cooldowns
        │
   ┌────┴───────────────────────────────────────────────────┐
   ▼                                                        ▼
Local llama.cpp                                Optional Cloud Fallbacks
(127.0.0.1:9931/v1)                            Groq · Gemini · OpenRouter :free · vLLM
                                               (Any OpenAI-compatible API · More providers coming soon)
        │
        ▼
SQLite WAL Traces + Evidence-Based Trace Explainer + X-InferenceOS-* Headers
```

### Honest Failover Semantics
- Failover runs **strictly before the first token is streamed** (`429` honoring `Retry-After`, `502`, `503`, `504`, connect errors, local OOM).
- If an upstream stream drops **after** tokens begin, InferenceOS emits a structured `mid_stream_disconnect` error—it never fakes mid-stream continuation.
- Preserves `tool_call_id`, `tool_name`, and validates JSON arguments across fallbacks.

---

## Configuration & Security
- Copy `inferenceos.example.yaml` → `inferenceos.yaml` and `.env.example` → `.env`.
- Optional cloud keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `INCEPTION_API_KEY`) are referenced by environment variable name only—never stored in YAML, SQLite traces, error responses, or frontend bundles.
- Any OpenAI-compatible cloud endpoint can be added in `inferenceos.yaml` today, with additional native cloud provider adapters coming soon.
- Inception Labs Mercury offers a one-time promotional trial token grant (100M tokens), not a recurring free tier.
- **Storage:** SQLite WAL (`./inferenceos.db`, configurable via `INFERENCEOS_DB_PATH` or `inferenceos.yaml`). Raw prompts and model responses are not persisted in trace records.
- See [SECURITY.md](./SECURITY.md) for the full threat model, hardening checklist, and private vulnerability reporting.

---

## Frontend Dashboard (Optional)
```bash
cd apps/web
npm install
npm run dev
```
Open `http://localhost:3000` for the live hardware strip, SQLite WAL trace dashboard, and interactive Performance Autopilot trace explainer (`/chat` provides the interactive chat console).

---

## Testing & Verification (Offline, Zero API Keys)

**Windows (PowerShell):**
```powershell
$env:PYTHONPATH="services/api;."
py -m pytest services/api/tests -v
```

**Linux / macOS (Bash):**
```bash
PYTHONPATH="services/api:." pytest services/api/tests -v
```

**Frontend lint & production build:**
```bash
cd apps/web
npm run lint
npm run build
```

---

## Release Roadmap

| Release | Status | Main Objective |
| --- | --- | --- |
| **`v0.1.0`** | **Live Now** | **Core Gateway + Performance Autopilot:** Hardware-aware routing (NVIDIA VRAM, AC/battery, `llama.cpp` slots), OpenAI `/v1` ingress, pre-token cloud failover (Groq, Gemini, OpenRouter, Inception Labs), SQLite WAL traces, `doctor`/`probe`/`explain` CLI, and evidence-based latency diagnostics. |
| **`v0.2.0`** | **Next (In Design)** | **Secret Firewall + Confidential Routing + Loop Guard:** Pure-Python pre-routing secret scanner (regex + entropy), `reroute_local`/`redact`/`block` policies, fail-closed local routing, repeated tool-failure Loop Guard with smart escalation, and offline `pytest` recall/latency benchmarks. |
| **`v0.3.0`** | **Planned** | **Provider Ecosystem + Hardware Expansion + Model Lifecycle:** Additional native cloud provider adapters (Cerebras, Mistral, Together, Fireworks, Anthropic, AWS Bedrock, etc.), Apple Silicon (Metal) & Linux AMD (`rocm-smi`) telemetry, Ollama slot adapter, Anthropic `/v1/messages` ingress, and idle model warm-pool auto-sleep/wake. |

---

## Contributing

InferenceOS is open source under the **Apache 2.0** license and actively welcoming contributors:
- **Security (`v0.2.0`):** Pure-Python secret detection rules, adversarial test corpora, and recall/latency benchmarks
- **Agent Intelligence (`v0.2.0`):** Loop Guard, prefix-cache session affinity, and additional `explain_trace()` diagnostic rules
- **Cloud & Runtime Ecosystem (`v0.3.0`):** Native cloud provider adapters, rate-limit header parsers, Ollama slot adapters, and Anthropic `/v1/messages` ingress
- **Hardware Telemetry (`v0.3.0`):** macOS Apple Silicon (Metal / unified memory) and Linux AMD (`rocm-smi` / `sysfs`) providers

Browse the [Issues](https://github.com/Amoghhosamane/InferenceOS/issues) tab for `good first issue` tickets, or open an issue with your OS/GPU or preferred cloud provider.

---

## License

Licensed under the Apache 2.0 License. See [LICENSE](./LICENSE) for details.
