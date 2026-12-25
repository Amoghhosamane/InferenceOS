# Contributing to InferenceOS

Thank you for helping build **InferenceOS** — a local-first, hardware-aware AI inference router.

## Local Setup (Zero API Keys, Zero Docker/Redis)

```bash
git clone https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS
pip install -e ".[dev]"

# Run the full offline Chaos Benchmark & OpenAI SDK test suite
PYTHONPATH="services/api:." pytest services/api/tests -v

# Check your local hardware snapshot
inferenceos doctor
```

On Windows PowerShell:
```powershell
$env:PYTHONPATH="services/api;."
py -m pytest services/api/tests -v
```

## Engineering Rules
- **Offline-first tests:** Every PR must pass `pytest services/api/tests -v` with zero API keys and zero external network calls (use `bench/mock_cloud.py`).
- **Pure routing boundary:** Never import FastAPI, SQLite, NVML, `psutil`, or HTTP clients inside `services/api/app/services/pure_router.py`.
- **Honest telemetry:** Missing rate-limit headers must report `"unknown"`, never `"unlimited"`. Never fake mid-stream continuation after tokens have started.
- **No raw secrets:** Reference environment variable names (`api_key_env`) only in YAML configs, tests, and docs.

## 5 `good first issue` Opportunities

Help us test and support hardware and runtimes we don't own directly:

1. **macOS Apple Silicon Metal Telemetry** — Add a graceful Apple Silicon unified-memory/thermal reader in `services/api/app/services/local_agent.py` (with unit tests mocking CLI output).
2. **Linux AMD ROCm Telemetry** — Add `rocm-smi` / sysfs free/total VRAM reader alongside the existing NVML reader in `services/api/app/services/local_agent.py`.
3. **Ollama Slot / Loaded-Model Adapter** — Poll Ollama's `/api/ps` and `/api/tags` to populate `slots_free` and model residency in the local telemetry snapshot.
4. **vLLM `/metrics` Scraper** — Parse Prometheus `/metrics` (queue depth, KV cache usage) from optional local vLLM workers into `hardware_snapshot`.
5. **Anthropic `/v1/messages` Ingress (v0.2 preview)** — Add a translation endpoint allowing Claude Code to route directly through InferenceOS without wrapper hacks.

See `.github/ISSUE_TEMPLATE/` for ready-to-file issue descriptions for all five.

## Roadmap Scope Boundary
- **v0.1.0 (Current):** Local `llama.cpp` + optional free-tier cloud routing, SQLite WAL traces, pure `evaluate_route()`, Typer CLI (`doctor`, `probe --quick`, `up`), offline Chaos Benchmark.
- **v0.2 (Next):** Anthropic `/v1/messages` ingress, `inferenceos replay` offline policy simulator, warm prefix-cache / slot pinning, P2P GPU sharing (`iroh` / `dumbpipe`).
- **v0.3+ (If requested):** Sandboxed Wasm policy plugins (`wasmtime` / Extism), team/LAN GPU pooling, multi-modal API probing.
