# Testing InferenceOS

Verify InferenceOS in four stages—from local installation and offline unit tests through real hardware guards, pre-token failover, and coding-agent integration.

---

## Stage 1: Install & Offline Test Suite

> **Network note:** `git clone` and `pip install` require internet access to fetch the repository and Python packages. **After dependencies are installed, the test suite runs without API keys or internet access.**

1. **Install in a clean virtual environment:**

   **Linux / macOS:**
   ```bash
   git clone https://github.com/Amoghhosamane/InferenceOS.git
   cd InferenceOS
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[gpu]"   # Non-NVIDIA / macOS: pip install -e .
   ```

   **Windows (PowerShell):**
   ```powershell
   git clone https://github.com/Amoghhosamane/InferenceOS.git
   cd InferenceOS
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[gpu]"   # Non-NVIDIA: pip install -e .
   ```

2. **Inspect detected hardware:**
   ```bash
   inferenceos doctor
   ```
   Verify that `doctor` reports your GPU free/total VRAM (or degrades cleanly on non-NVIDIA hardware), current AC/battery state, SQLite WAL path, and local `llama-server` reachability.

3. **Run the offline test suite (zero API keys, zero internet required):**

   **Linux / macOS:**
   ```bash
   PYTHONPATH="services/api:." pytest services/api/tests -v
   ```

   **Windows (PowerShell):**
   ```powershell
   $env:PYTHONPATH="services/api;."
   py -m pytest services/api/tests -v
   ```

---

## Stage 2: First Live Request & Backend Proof

Start the gateway (`inferenceos up`) with either a local `llama-server` running on `127.0.0.1:9931` or an optional cloud provider key exported in your shell. Send one test completion with `-i` so HTTP response headers are visible:

```bash
curl -i http://127.0.0.1:8787/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer local" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Say hello in 5 words."}]
  }'
```

**Verify:**
- The response returns valid OpenAI-compatible JSON.
- Inspect the emitted InferenceOS headers:
  - `X-InferenceOS-Trace-Id`
  - `X-InferenceOS-Selected`
  - `X-InferenceOS-Reason`
  - `X-InferenceOS-VRAM-Free-MB`
- Run `inferenceos explain` to verify the recorded trace shows the selected backend, mutually exclusive stage timings (`route`, `queue`, `prefill`, `decode`), cumulative `TTFT`, and observed hardware facts.

---

## Stage 3: Hardware Guards, Failover & Failure Isolation

| Test | How to Trigger | Expected Result |
| --- | --- | --- |
| **1. Battery Guard** | Unplug the laptop charger and send a request. | Cloud fallback permitted & configured: skips local GPU and routes to an eligible cloud provider. Prohibited or unavailable: returns a clear guard/error reason (`on_battery`). |
| **2. Pre-Token Failover** | Stop local `llama-server` (`Ctrl+C`) while `inferenceos up` stays running, then send a request (with cloud fallback configured). | Failover runs **only before the first streamed token**. After streaming begins, InferenceOS emits a structured `mid_stream_disconnect` error instead of retrying. |
| **3. Slot Saturation & Diagnosis** | Send 4–5 concurrent requests against a local `llama-server` with `--parallel 1` or `2`, then run `inferenceos explain`. | Reports slot saturation with observed evidence (`queue_wait_ms`, `slots_busy`, `slots_total`). |
| **4. Endpoint Probe** | Run `inferenceos probe http://127.0.0.1:9931/v1 --quick` | Verifies endpoint reachability, streaming support, and measured latency using minimal `max_tokens=8`. |
| **5. Explainer Failure Isolation** | Pass an incomplete or malformed trace record to `explain_trace()`. | Core inference continues unaffected; returns a safe partial diagnosis (`confidence: low`, `incomplete_trace_data`). |

---

## Stage 4: Coding Agent & Privacy Verification

1. Start the optional local dashboard (`cd apps/web && npm run dev`) and open `http://localhost:3000`.
2. Connect **Cline**, **Continue**, or **OpenCode** to `http://127.0.0.1:8787/v1` with `model: auto` and run a real editing or explanation prompt.
3. Verify privacy boundaries across all three surfaces:
   - **SQLite traces:** No raw prompts, model responses, or API keys are stored.
   - **Dashboard:** No raw prompts or provider credentials appear in the UI, network responses, or browser bundle.
   - **Cloud routing:** When optional cloud fallback is enabled and selected for a request, prompts are transmitted to that configured third-party cloud provider under its terms. Leave cloud keys unset for purely local operation.
