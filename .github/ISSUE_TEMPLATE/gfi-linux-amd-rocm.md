---
name: "Good First Issue: Linux AMD ROCm Telemetry"
about: Add ROCm VRAM and temperature telemetry fallback on Linux AMD GPUs
title: "[good first issue] Linux AMD ROCm VRAM telemetry reader"
labels: ["good first issue", "hardware", "linux"]
---

### Goal
Extend `read_gpu_telemetry()` in `services/api/app/services/local_agent.py` to detect AMD GPUs on Linux via `rocm-smi` (or `/sys/class/drm`) when NVIDIA NVML is unavailable.

### Acceptance Criteria
- Returns the same normalized dict shape (`available`, `source: "rocm-smi"`, `vram_free_mb`, `vram_total_mb`, `temperature_c`, `utilization_pct`).
- Background timer rate-limited (no per-request subprocess spawning).
- Offline pytest unit test with mocked `rocm-smi` output.
