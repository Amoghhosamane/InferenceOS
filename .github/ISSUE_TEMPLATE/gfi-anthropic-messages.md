---
name: "Good First Issue: Anthropic /v1/messages Ingress"
about: Translate Anthropic /v1/messages to InferenceOS routing for Claude Code
title: "[good first issue] Anthropic /v1/messages ingress endpoint (v0.2)"
labels: ["good first issue", "api", "v0.2"]
---

### Goal
Add a `/v1/messages` FastAPI endpoint (or passthrough for `llama-server` `/v1/messages`) so Claude Code can plug directly into InferenceOS without wrapper scripts.

### Acceptance Criteria
- Reuses `evaluate_route()` and SQLite WAL trace recording.
- Preserves honest pre-first-token-only failover and `X-InferenceOS-*` headers.
- Includes an offline pytest test against `bench/mock_cloud.py`.
