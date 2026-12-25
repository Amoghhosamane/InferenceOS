---
name: "Good First Issue: vLLM /metrics Scraper"
about: Parse vLLM Prometheus /metrics for queue depth and KV-cache usage
title: "[good first issue] vLLM /metrics scraper for optional local workers"
labels: ["good first issue", "runtime", "vllm"]
---

### Goal
Parse vLLM's Prometheus `/metrics` endpoint (e.g. `num_requests_waiting`, `gpu_cache_usage_perc`) for optional local vLLM workers and surface it in `/api/v1/hardware`.

### Acceptance Criteria
- Gracefully disabled when no vLLM URL is configured.
- Pure parser helper tested offline against a fixture snapshot in `services/api/tests/`.
- No new mandatory runtime dependencies (use stdlib parsing).
