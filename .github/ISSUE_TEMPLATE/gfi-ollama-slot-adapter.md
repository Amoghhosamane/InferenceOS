---
name: "Good First Issue: Ollama Slot Adapter"
about: Poll Ollama /api/ps and /api/tags into the local node telemetry snapshot
title: "[good first issue] Ollama /api/ps & loaded-model slot adapter"
labels: ["good first issue", "runtime", "ollama"]
---

### Goal
Add an optional Ollama poller alongside `poll_llama_server()` in `services/api/app/services/local_agent.py` so users running Ollama get accurate loaded-model and concurrency signals.

### Acceptance Criteria
- Reads `/api/tags` and `/api/ps` with a short timeout (`1.5s`).
- Never blocks startup when Ollama isn't running.
- Add offline mock HTTP test in `services/api/tests/`.
