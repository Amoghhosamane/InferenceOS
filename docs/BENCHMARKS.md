# InferenceOS Benchmarks & Latency Evaluation

This document records measured evaluation methodology and observed performance data on the local FastAPI SSE gateway (`POST /api/v1/chat/stream`).

## 1. Methodology
- **Target Endpoint:** `POST /api/v1/chat/stream`
- **Protocol:** HTTP/1.1 Server-Sent Events (SSE) via `httpx.AsyncClient` (keep-alive pool)
- **Workload Concurrency:** 1, 5, 20, and 50 concurrent workers (`ENABLE_DISTRIBUTED_RATE_LIMIT=false`)
- **Prompt:** `"Benchmark synthetic request for latency profiling"`
- **Hardware/Environment:** Windows (Python 3.13.7), Local loopback (`127.0.0.1:8009`)
- **Mode:** Deterministic Mock Mode (`MOCK_MODE=true`, model `mock-fast-chat`, 10 chunks × 30ms simulated sleep)

> **Notice:** These measurements capture FastAPI gateway overhead, SSE framing, client parsing, and `MockAdapter` synthetic streaming. Live upstream provider latency depends on external API load and network hops and is not benchmarked here.

## 2. Measured Mock-Mode Benchmark Data (Observed Session Run)

| Concurrency | Total Requests | Success Rate | p50 TTFT (ms) | p50 Latency (ms) | p95 Latency (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1 Worker** | 20 | 100% (20/20) | 46.32 ms | 344.02 ms | 392.82 ms |
| **5 Workers** | 20 | 100% (20/20) | 43.57 ms | 342.10 ms | 425.99 ms |
| **20 Workers** | 20 | 100% (20/20) | 58.50 ms | 349.57 ms | 375.71 ms |
| **50 Workers** | 50 | 100% (50/50) | 107.37 ms | 427.04 ms | 453.02 ms |

Aggregated server `/api/v1/metrics` across all 110 requests:
- `total_requests`: 110, `successful_requests`: 110, `failed_requests`: 0
- `p50_latency_ms`: 344.61 ms, `p95_latency_ms`: 394.89 ms, `p50_ttft_ms`: 38.15 ms
- `total_tokens`: 7,590 (mock-counted)

## 3. Pytest Suite Speedup (Redis Offline Negative-Cache Optimization)
- **Before (`CacheRateLimitService.get_redis` retrying dead localhost:6379 per call):** 24 tests in `48.09s`
- **After (30s negative-cache cooldown + 0.5s connect timeout in `services/api/app/services/cache.py`):** 30 tests in `4.74s`

## 4. Reproduction Command
Start uvicorn in mock mode (`MOCK_MODE=true`, `ENABLE_DISTRIBUTED_RATE_LIMIT=false`) and run:
```powershell
$env:PYTHONPATH="C:\Desktop\gitProjects\Interference\services\api"
py services/api/benchmark.py
```
