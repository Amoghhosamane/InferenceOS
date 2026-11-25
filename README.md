# InferenceOS

High-Performance Unified Multi-Model AI Gateway & Developer Platform

[![CI - Test & Quality Gates](https://github.com/Amoghhosamane/InferenceOS/actions/workflows/ci.yml/badge.svg)](https://github.com/Amoghhosamane/InferenceOS/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.13](https://img.shields.io/badge/Python-3.13-blue)](https://www.python.org/)
[![Next.js: 15.1](https://img.shields.io/badge/Next.js-15.1-black)](https://nextjs.org/)
[![Database: PostgreSQL](https://img.shields.io/badge/Database-PostgreSQL%20%2B%20SQLAlchemy%202.x-336791)](https://www.postgresql.org/)
[![Cache: Redis](https://img.shields.io/badge/Cache-Redis-DC382D)](https://redis.io/)

---

## Executive Summary

InferenceOS is an enterprise-grade AI model gateway and developer orchestration platform engineered with a strict free-tier-first philosophy. It unifies disparate large language model providers—including Groq (OpenAI GPT-OSS and Qwen open-weights), Google Gemini (AI Studio), OpenRouter (strictly verified `:free` endpoints), Inception Labs Mercury (diffusion LLMs via promotional trial credits), and self-hosted vLLM workers—behind a unified, low-latency Server-Sent Events (SSE) streaming API and a minimalist, Gemini-inspired web interface.

The system incorporates fail-closed billing safeguards, intelligent heuristic routing with zero-cost fallback, client-side stream abort controls, end-to-end request telemetry (p50/p95 latency and Time-to-First-Token tracking without simulated GPU telemetry), and asynchronous local persistence.

---

## System Architecture

```
                                  +---------------------------------------+
                                  |     InferenceOS Web Client            |
                                  |   Next.js 15 (App Router), React,     |
                                  |   TypeScript, Tailwind CSS, Lucide    |
                                  |   Deployed on Vercel                  |
                                  +-------------------+-------------------+
                                                      |
                                                      | SSE / JSON REST
                                                      v
                                  +---------------------------------------+
                                  |       InferenceOS API Gateway         |
                                  |     FastAPI, Python 3.13, Pydantic    |
                                  |  - Strict Model Allowlist Guardrail   |
                                  |  - Fail-Closed Billing Protection     |
                                  |  - Asynchronous SSE Stream Engine     |
                                  |  - Deployed on Render                 |
                                  +----+-----------+-----------+----+-----+
                                       |           |           |    |
           +---------------------------+           |           |    +---------------------------+
           |                                       |           |                                |
           v                                       v           v                                v
+----------------------+              +----------------------+ +--------------------+ +----------------------+
|     Groq Adapter     |              |    Gemini Adapter    | | OpenRouter Adapter | |  Inception Adapter   |
| openai/gpt-oss-20b   |              | gemini-2.0-flash     | | meta-llama/:free   | | mercury-3 (dLLM)     |
| openai/gpt-oss-120b  |              | gemini-1.5-flash     | | qwen-2.5-coder/:free| | mercury-voice         |
| qwen/qwen3.8-27b     |              | gemini-1.5-flash-8b  | | (strictly :free)   | | (trial credits only) |
| llama-3.3-70b        |              +----------------------+ +--------------------+ +----------------------+
+----------------------+                         |
           |                                     v
           |                      +------------------------------+
           |                      |  PostgreSQL / SQLAlchemy     |
           |                      |  Asyncpg + Alembic Migrations|
           |                      |  Conversations & Messages    |
           |                      +------------------------------+
           |                                     |
           |                                     v
           |                      +------------------------------+
           |                      |  Redis (aioredis)            |
           |                      |  Sliding Window Rate Limiter |
           |                      +------------------------------+
           v
+----------------------+
| Local vLLM Worker    |
| Port 8001 Isolation  |
| OpenAI API Spec      |
+----------------------+
```

## Local Development Instructions

### 1. Prerequisites
- Python 3.10+ (tested on Python 3.13)
- Node.js 18+ and npm

### 2. Configure Environment
```bash
cp .env.example .env
```

### 3. Run Backend Gateway
```powershell
python -m pip install -r services/api/requirements.txt
cd services/api
alembic upgrade head
$env:PYTHONPATH="."
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
API Documentation: `http://127.0.0.1:8000/docs`
Health Check: `GET http://127.0.0.1:8000/api/v1/health`
Readiness Probe: `GET http://127.0.0.1:8000/api/v1/ready`

### 4. Run Frontend Client
```powershell
cd apps/web
npm install
npm run dev
```
Open `http://localhost:3000` in your browser.

---

## Testing & Quality Verification

```powershell
# Run backend test suite (21 passing tests)
$env:PYTHONPATH="services/api"
python -m pytest services/api/tests -v

# Run production frontend build
cd apps/web
npm run build

# Run latency benchmark harness
python services/api/benchmark.py
```

---

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
