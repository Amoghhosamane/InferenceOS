---
name: "Good First Issue: macOS Apple Silicon Metal Telemetry"
about: Add unified memory / power telemetry reader for Apple Silicon Macs
title: "[good first issue] macOS Apple Silicon Metal telemetry reader"
labels: ["good first issue", "hardware", "macos"]
---

### Goal
Add a graceful Apple Silicon telemetry reader in `services/api/app/services/local_agent.py` so macOS hosts report available memory headroom instead of returning `unavailable`.

### Acceptance Criteria
- Must degrade gracefully when commands/frameworks are unavailable (never crash on Linux/Windows).
- Zero subprocess calls at module import time; run inside the background poller only.
- Keep `services/api/app/services/pure_router.py` side-effect-free.
- Include offline unit tests mocking macOS command output in `services/api/tests/`.
