"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, Cloud, Copy, Cpu, RefreshCw, Terminal } from "lucide-react";
import PixelBlast from "@/components/PixelBlast";
import ReflectiveCard from "@/components/ReflectiveCard";
import LocalInstallCard from "@/components/LocalInstallCard";
import { fetchAnalyticsSummary, fetchLiveTelemetry, fetchTraceExplain, fetchTraces } from "@/lib/api";
import { AnalyticsSummary, LiveTelemetry, RouteTrace, TraceExplanation } from "@/lib/types";

type OsTab = "windows" | "linux";
type IdeTab = "cline" | "continue" | "opencode";

const INSTALL_COMMANDS: Record<OsTab, { label: string; commands: string }> = {
  windows: {
    label: "Windows (PowerShell)",
    commands: `git clone -b mvp-level-1 https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS; pip install -e .

inferenceos doctor
inferenceos probe http://127.0.0.1:9931/v1
inferenceos up`,
  },
  linux: {
    label: "Linux",
    commands: `git clone -b mvp-level-1 https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS && pip install -e .

inferenceos doctor
inferenceos probe http://127.0.0.1:9931/v1
inferenceos up`,
  },
};

const SAMPLE_OUTPUT = `InferenceOS v0.1.0 — System Doctor
┌──────────────────┬────────┬────────────────────────────────────────────────┐
│ Check            │ Status │ Detail                                         │
├──────────────────┼────────┼────────────────────────────────────────────────┤
│ Python / OS      │ PASS   │ Python 3.13 · Windows / Linux                  │
│ GPU / VRAM       │ PASS   │ Free/Total VRAM, temp, utilization (nvml)      │
│ AC Power         │ PASS   │ Plugged in [psutil]                            │
│ llama-server     │ PASS   │ http://127.0.0.1:9931/v1 · slots free          │
│ SQLite WAL       │ PASS   │ ./inferenceos.db (journal_mode=wal)            │
│ Env: GROQ_API_KEY│ WARN   │ not set (optional cloud fallback disabled)     │
└──────────────────┴────────┴────────────────────────────────────────────────┘

InferenceOS Probe — http://127.0.0.1:9931/v1
  Protocol            : llama.cpp
  streaming           : PASS
  tool_calling        : PASS (1 valid call)
  parallel_tool_calls : PASS (2 valid calls)
  Rate Limits         : req=unknown/unknown · tok=unknown/unknown
  Agent suitability   : FULL`;

const SCENARIO_CARDS = [
  {
    title: "01 · LOCAL AI",
    prompt: `"Write a simple Python function."`,
    route: "→ Sent to your local AI (llama.cpp)",
    body: "Runs on your laptop's available GPU and VRAM when plugged in and local slots are free.",
    statusColor: "#4E9A68",
    icon: Cpu,
  },
  {
    title: "02 · CLOUD AI",
    prompt: `"Analyze my entire project and find bugs."`,
    route: "→ Routed to an eligible cloud provider",
    body: "Connect multiple cloud inference providers or any OpenAI-compatible endpoint when local VRAM is low, slots are busy, or your laptop is on battery.",
    statusColor: "#849456",
    icon: Cloud,
  },
  {
    title: "03 · AUTOMATIC FALLBACK",
    prompt: `"Cloud provider returned 429 rate limit."`,
    route: "→ Retries next configured eligible provider",
    body: "Switches automatically before the first token streams—no manual provider switching required.",
    statusColor: "#849456",
    icon: RefreshCw,
  },
];

const WORKFLOW_STEPS = [
  {
    index: "01",
    title: "Install",
    body: "Run locally on Windows or Linux with SQLite WAL traces and zero Docker or Redis.",
  },
  {
    index: "02",
    title: "Connect",
    body: "Point to a local llama.cpp server or any OpenAI-compatible endpoint.",
  },
  {
    index: "03",
    title: "Probe",
    body: "Verify streaming, sequential & parallel tool calling, TTFT/TPOT, and rate-limit headers.",
  },
  {
    index: "04",
    title: "Route",
    body: "Choose local GPU or cloud fallbacks based on VRAM headroom, AC power, and free_only quotas.",
  },
];

const PYTHON_SNIPPET = `from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8787/v1",
    api_key="local",  # No cloud key required for local routing
)

response = client.chat.completions.create(
    model="auto",
    messages=[
        {
            "role": "user",
            "content": "Explain SQLite WAL mode concisely.",
        }
    ],
    stream=False,
)

print(response.choices[0].message.content)`;

const IDE_SNIPPETS: Record<IdeTab, { label: string; code: string }> = {
  cline: {
    label: "Cline",
    code: `{
  "baseUrl": "http://127.0.0.1:8787/v1",
  "apiKey": "local",
  "modelId": "auto"
}`,
  },
  continue: {
    label: "Continue",
    code: `models:
  - name: InferenceOS
    provider: openai
    apiBase: http://127.0.0.1:8787/v1
    apiKey: local
    model: auto`,
  },
  opencode: {
    label: "OpenCode",
    code: `{
  "provider": {
    "inferenceos": {
      "options": { "baseURL": "http://127.0.0.1:8787/v1", "apiKey": "local" },
      "models": { "auto": {} }
    }
  }
}`,
  },
};

const THREE_PILLARS = [
  {
    index: "01",
    title: "Observe",
    body: "Hardware telemetry, SQLite WAL traces, and evidence-based latency diagnostics.",
  },
  {
    index: "02",
    title: "Optimize",
    body: "Hardware-aware routing, slot scheduling, and pre-first-token cloud failover (Groq, Gemini, OpenRouter, Inception Labs — more cloud providers coming soon).",
  },
  {
    index: "03",
    title: "Protect",
    body: "VRAM & battery guards, zero stored secrets in YAML/DB/frontend, fail-closed free_only: true, and v0.2.0 Secret Firewall & Confidential Routing.",
  },
];

const SAMPLE_DIAGNOSIS: TraceExplanation = {
  trace_id: "sample-482",
  selected_backend: "local/llama-server",
  fallback_backend: null,
  model_name: "local/llama",
  request_status: "success",
  cache_status: "miss",
  prompt_tokens: 4120,
  completion_tokens: 318,
  summary: "Slot saturation and possible cold prefill accounted for most of the 12.1s request duration.",
  observed_facts: [
    "selected_backend=local/llama-server",
    "cache_status=miss",
    "ttft_ms=8000",
  ],
  stages_ms: {
    route_ms: 3,
    queue_wait_ms: 4100,
    prefill_ms: 3897,
    decode_ms: 4100,
    request_total_ms: 12100,
  },
  cumulative_metrics: {
    ttft_ms: 8000,
  },
  bottlenecks: [
    {
      cause: "Slot saturation waited 4.1s for an open local slot",
      confidence: "high",
      evidence: ["queue_wait_ms=4100", "slots_busy=4", "slots_total=4"],
      recommendation: "Increase llama-server --parallel or enable cloud spillover on slot saturation.",
    },
    {
      cause: "Possible cold prefill or upstream queue delay",
      confidence: "medium",
      evidence: ["cache_status=miss", "prefill_ms=3897"],
      recommendation: "Keep active agent sessions pinned to a warm backend to reduce repeated prompt prefill.",
    },
  ],
};

function DiagnosisPanel({
  diagnosis,
  isSample = false,
}: {
  diagnosis: TraceExplanation;
  isSample?: boolean;
}) {
  const { stages_ms, cumulative_metrics, bottlenecks } = diagnosis;
  const total = Math.max(stages_ms.request_total_ms, 1);
  const segs = [
    { label: "route", ms: stages_ms.route_ms, color: "#637065" },
    { label: "queue", ms: stages_ms.queue_wait_ms, color: "#B85C4F" },
    { label: "prefill", ms: stages_ms.prefill_ms, color: "#849456" },
    { label: "decode", ms: stages_ms.decode_ms, color: "#4E9A68" },
  ];

  return (
    <div className="border-t border-[#1E2A21] bg-[#060807]/80 p-4 font-mono text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] uppercase tracking-[0.12em] text-[#849456]">
          {isSample
            ? "Illustrative sample diagnosis — start gateway with inferenceos up for live traces"
            : "Performance Autopilot Diagnosis"}
        </span>
        <span className="text-[11px] text-[#9CA89E]">
          {stages_ms.request_total_ms.toFixed(0)}ms total · Cumulative TTFT:{" "}
          <span className="text-[#EDF1ED]">
            {cumulative_metrics.ttft_ms != null ? `${cumulative_metrics.ttft_ms.toFixed(0)}ms` : "n/a"}
          </span>
        </span>
      </div>

      {/* Metadata Strip */}
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[#9CA89E]">
        <span>
          backend=<span className="text-[#A3B372]">{diagnosis.selected_backend}</span>
        </span>
        {diagnosis.fallback_backend && (
          <span>
            fallback=<span className="text-[#A3B372]">{diagnosis.fallback_backend}</span>
          </span>
        )}
        <span>
          model=<span className="text-[#EDF1ED]">{diagnosis.model_name || "—"}</span>
        </span>
        <span>
          status=<span className="text-[#EDF1ED]">{diagnosis.request_status || "—"}</span>
        </span>
        <span>
          cache=<span className="text-[#EDF1ED]">{diagnosis.cache_status || "unknown"}</span>
        </span>
        <span>
          tokens=
          <span className="text-[#EDF1ED]">
            {diagnosis.prompt_tokens ?? "—"} / {diagnosis.completion_tokens ?? "—"}
          </span>
        </span>
      </div>

      {/* Mutually Exclusive Stage Stacked Bar */}
      <div className="mt-3 flex h-2.5 w-full overflow-hidden bg-[#141C16]">
        {segs.map((s) =>
          s.ms > 0 ? (
            <div
              key={s.label}
              title={`${s.label}: ${s.ms.toFixed(0)}ms`}
              style={{ width: `${Math.max(1.5, (s.ms / total) * 100)}%`, backgroundColor: s.color }}
            />
          ) : null
        )}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[#9CA89E]">
        {segs.map((s) => (
          <span key={s.label} className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2 w-2" style={{ backgroundColor: s.color }} aria-hidden="true" />
            {s.label}: {s.ms.toFixed(0)}ms
          </span>
        ))}
      </div>

      <p className="mt-3 text-xs leading-relaxed text-[#EDF1ED]">{diagnosis.summary}</p>

      {/* Bottlenecks */}
      {bottlenecks.length > 0 ? (
        <div className="mt-3 space-y-2">
          {bottlenecks.map((b, idx) => {
            const conf = b.confidence.toUpperCase();
            const badgeColor =
              conf === "HIGH"
                ? "border-[#B85C4F]/60 text-[#B85C4F]"
                : conf === "MEDIUM"
                ? "border-[#849456] text-[#A3B372]"
                : "border-[#2E3E31] text-[#9CA89E]";
            return (
              <div key={idx} className="border border-[#1E2A21] bg-[#0D120E] p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`border px-1.5 py-0.5 text-[10px] ${badgeColor}`}>{conf}</span>
                  <span className="text-[#EDF1ED]">{b.cause}</span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {b.evidence.map((ev) => (
                    <span
                      key={ev}
                      className="border border-[#1E2A21] bg-[#141C16] px-1.5 py-0.5 text-[10px] text-[#9CA89E]"
                    >
                      {ev}
                    </span>
                  ))}
                </div>
                <div className="mt-2 text-[11px] text-[#A3B372]">→ {b.recommendation}</div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="mt-3 text-[11px] text-[#4E9A68]">
          No bottlenecks detected (healthy fast path).
        </div>
      )}
    </div>
  );
}

function buildDemoSnapshot(tick: number): {
  telemetry: LiveTelemetry;
  analytics: AnalyticsSummary;
  traces: RouteTrace[];
} {
  const wave = Math.sin(tick * 0.7);
  const vramUsed = Math.round(2150 + wave * 480 + ((tick % 3) * 110));
  const vramTotal = 6144;
  const vramFree = vramTotal - vramUsed;
  const freeSlots = tick % 4 === 0 ? 1 : tick % 3 === 0 ? 2 : 3;
  const localReqs = 42 + tick;
  const cloudReqs = 12 + Math.floor(tick / 3);
  const totalReqs = localReqs + cloudReqs;
  const localPct = Number(((localReqs / totalReqs) * 100).toFixed(1));
  const foAttempts = 5 + Math.floor(tick / 6);
  const foSurvived = foAttempts;
  const medTtft = Math.round(148 + wave * 28);
  const now = Date.now() / 1000;

  return {
    telemetry: {
      vram_free_mb: vramFree,
      vram_total_mb: vramTotal,
      nvml_available: true,
      gpu_source: "simulated_demo",
      ac_power: true,
      llama_healthy: true,
      llama_free_slots: freeSlots,
      llama_total_slots: 4,
      reserved_vram_mb: freeSlots < 4 ? (4 - freeSlots) * 512 : 0,
      updated_at: now,
    },
    analytics: {
      hours: 24,
      total_requests: totalReqs,
      local_requests: localReqs,
      cloud_requests: cloudReqs,
      local_pct: localPct,
      failover_attempts: foAttempts,
      failover_survived: foSurvived,
      failover_survival_pct: 100.0,
      median_ttft_ms: medTtft,
      total_errors: 2,
      guard_rejections: {
        VRAM_LOW: 6 + Math.floor(tick / 5),
        SLOTS_BUSY: 4 + Math.floor(tick / 7),
        ON_BATTERY: 2,
      },
      backend_latency: [
        {
          selected_backend: "local/llama-server",
          selected_model: "local/llama",
          count: localReqs,
          p50_ttft_ms: Math.round(135 + wave * 18),
          p95_ttft_ms: Math.round(410 + wave * 42),
          p50_tpot_ms: Math.round(18 + wave * 3),
        },
        {
          selected_backend: "cloud/groq",
          selected_model: "openai/gpt-oss-20b",
          count: cloudReqs,
          p50_ttft_ms: Math.round(285 + wave * 24),
          p95_ttft_ms: Math.round(620 + wave * 50),
          p50_tpot_ms: Math.round(9 + wave * 2),
        },
      ],
      error_breakdown: [{ selected_backend: "cloud/groq", error_code: "http_429", count: 2 }],
    },
    traces: [
      {
        trace_id: "sample-482",
        created_at: now - 4,
        requested_model: "auto",
        selected_backend: "local/llama-server",
        selected_model: "local/llama",
        model_name: "local/llama",
        decision_reason: "local healthy, VRAM fits (simulated)",
        rejections: [],
        request_status: "success",
        vram_free_mb: vramFree,
        ac_power: true,
        ttft_ms: medTtft,
        tpot_ms: 18,
        fallback_count: 0,
        status: "ok",
        error_code: null,
      },
      {
        trace_id: "sample-481",
        created_at: now - 22,
        requested_model: "auto",
        selected_backend: "cloud/groq",
        fallback_backend: "cloud/groq",
        selected_model: "openai/gpt-oss-20b",
        model_name: "openai/gpt-oss-20b",
        decision_reason: "eligible cloud (groq); skipped=local-llama:insufficient_vram",
        rejections: [{ backend: "local-llama", model: "local/llama", code: "insufficient_vram", reason: "simulated" }],
        request_status: "success",
        vram_free_mb: 1820,
        ac_power: true,
        ttft_ms: 294,
        tpot_ms: 9,
        fallback_count: 1,
        status: "ok",
        error_code: null,
      },
    ],
  };
}

export default function HomePage() {
  const [osTab, setOsTab] = useState<OsTab>("windows");
  const [ideTab, setIdeTab] = useState<IdeTab>("cline");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [traces, setTraces] = useState<RouteTrace[]>([]);
  const [telemetry, setTelemetry] = useState<LiveTelemetry | null>(null);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [gatewayState, setGatewayState] = useState<"loading" | "online" | "offline">("loading");
  const [demoTick, setDemoTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [expandedTraceId, setExpandedTraceId] = useState<string | null>(null);
  const [traceExplanations, setTraceExplanations] = useState<Record<string, TraceExplanation>>({});
  const [explainLoadingId, setExplainLoadingId] = useState<string | null>(null);

  const toggleTraceExplain = async (traceId: string) => {
    if (expandedTraceId === traceId) {
      setExpandedTraceId(null);
      return;
    }
    setExpandedTraceId(traceId);
    if (traceExplanations[traceId]) return;
    setExplainLoadingId(traceId);
    try {
      const exp = await fetchTraceExplain(traceId);
      setTraceExplanations((prev) => ({ ...prev, [traceId]: exp }));
    } catch {
      // leave empty cleanly if offline
    } finally {
      setExplainLoadingId(null);
    }
  };

  const loadLiveState = useCallback(async () => {
    setRefreshing(true);
    try {
      const [traceRes, telRes, anaRes] = await Promise.all([
        fetchTraces(15),
        fetchLiveTelemetry(),
        fetchAnalyticsSummary(24),
      ]);
      setTraces(traceRes.traces || []);
      setTelemetry(telRes);
      setAnalytics(anaRes);
      setGatewayState("online");
    } catch {
      setGatewayState("offline");
      setTraces([]);
      setTelemetry(null);
      setAnalytics(null);
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadLiveState();
    const id = setInterval(async () => {
      try {
        const tel = await fetchLiveTelemetry();
        setTelemetry(tel);
        setGatewayState("online");
      } catch {
        setGatewayState("offline");
      }
    }, 5000);
    return () => clearInterval(id);
  }, [loadLiveState]);

  useEffect(() => {
    if (gatewayState !== "offline") return;
    const t = setInterval(() => setDemoTick((n) => n + 1), 2500);
    return () => clearInterval(t);
  }, [gatewayState]);

  const demoData = gatewayState === "offline" ? buildDemoSnapshot(demoTick) : null;
  const viewTelemetry = gatewayState === "online" ? telemetry : demoData?.telemetry ?? null;
  const viewAnalytics = gatewayState === "online" ? analytics : demoData?.analytics ?? null;
  const viewTraces = gatewayState === "online" ? traces : demoData?.traces ?? [];

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1600);
    } catch {
      setCopiedId(null);
    }
  };

  return (
    <div className="min-h-[100dvh] bg-[#060807] text-[#EDF1ED]">
      {/* A. Minimal Navbar */}
      <header className="sticky top-0 z-30 border-b border-[#1E2A21] bg-[#060807]/95 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-2.5">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/inferenceos-logo.png" alt="InferenceOS logo" className="h-9 w-9 object-contain" />
            <span className="text-sm font-semibold tracking-tight text-[#EDF1ED]">InferenceOS</span>
            <span className="font-mono text-xs text-[#637065]">v0.1.0</span>
            {gatewayState === "online" && (
              <span
                className="hidden items-center gap-1.5 border border-[#1E2A21] bg-[#0D120E] px-2 py-0.5 font-mono text-[10px] lg:inline-flex"
                title="Local gateway connected at http://127.0.0.1:8787"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[#4E9A68]" aria-hidden="true" />
                <span className="text-[#4E9A68]">GATEWAY LIVE</span>
              </span>
            )}
          </div>
          <nav className="flex items-center gap-4 text-xs text-[#9CA89E] sm:gap-5">
            <a href="#pillars" className="hidden transition hover:text-[#A3B372] md:inline">
              Pillars
            </a>
            <a href="#install" className="transition hover:text-[#A3B372]">
              Install
            </a>
            <a href="#dashboard" className="transition hover:text-[#A3B372]">
              Dashboard
            </a>
            <a href="#roadmap" className="hidden transition hover:text-[#A3B372] sm:inline">
              Roadmap
            </a>
            <Link href="/chat" className="hidden font-mono transition hover:text-[#A3B372] sm:inline">
              /chat
            </Link>
            <a
              href="https://github.com/Amoghhosamane/InferenceOS"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 border border-[#2E3E31] bg-[#0D120E] px-3 py-1 font-mono text-xs text-[#EDF1ED] transition hover:border-[#4E5A36] hover:text-[#A3B372]"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.55 0-.27-.01-1.17-.02-2.12-3.2.7-3.87-1.36-3.87-1.36-.52-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.55-.29-5.24-1.28-5.24-5.68 0-1.25.45-2.28 1.18-3.08-.12-.29-.51-1.46.11-3.05 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.62 1.59.23 2.76.11 3.05.74.8 1.18 1.83 1.18 3.08 0 4.41-2.69 5.38-5.25 5.67.41.35.78 1.05.78 2.12 0 1.53-.01 2.76-.01 3.14 0 .31.21.67.8.55A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z" />
              </svg>
              GitHub
            </a>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
        {/* B. Hero Section with subtle PixelBlast WebGL2 olive/forest canvas */}
        <section className="relative overflow-hidden border-b border-[#1E2A21] py-16 sm:py-24">
          <div className="pointer-events-none absolute inset-0 -z-0 opacity-45" aria-hidden="true">
            <PixelBlast
              variant="square"
              pixelSize={3}
              color="#4E5A36"
              accentColor="#A3B372"
              patternScale={2}
              patternDensity={0.9}
              softness={0.6}
              glow={0.25}
              twinkle={0.2}
              drift={0.18}
              hoverEffect="reveal"
              enableRipples
              edgeFade={0.35}
              speed={0.45}
              driftAngle={30}
              hoverRadius={140}
              rippleSpeed={0.3}
              rippleThickness={0.1}
              rippleIntensityScale={0.85}
              intro
              lightMode={false}
            />
          </div>
          <div className="relative z-10">
            <p className="font-mono text-xs uppercase tracking-[0.14em] text-[#849456]">
              Open-source · Local-first · Apache 2.0
            </p>
            <h1 className="mt-4 max-w-3xl text-3xl font-semibold tracking-tight text-[#EDF1ED] sm:text-5xl sm:leading-[1.1]">
              Your GPU. Every model. One intelligent inference layer.
            </h1>
            <p className="mt-5 max-w-2xl text-base leading-relaxed text-[#9CA89E] sm:text-lg">
              Hardware-aware inference routing for AI developers and coding agents. Probe local
              and compatible inference endpoints for streaming, tool-call reliability, and latency.
              Automatically route requests across local GPUs and cloud providers based on hardware
              capacity, performance, and routing policies.
            </p>
            <p className="mt-4 font-mono text-xs uppercase tracking-[0.14em] text-[#A3B372]">
              Observe · Optimize · Protect
            </p>

            <div className="mt-8 flex flex-wrap items-center gap-3">
              <a
                href="#install"
                className="inline-flex items-center gap-2 border border-[#296B46] bg-[#1F5436] px-5 py-2.5 text-sm font-medium text-[#EDF1ED] transition hover:bg-[#296B46] focus:outline-none focus:ring-2 focus:ring-[#849456]"
              >
                Install Locally
                <ArrowRight size={15} />
              </a>
              <a
                href="https://github.com/Amoghhosamane/InferenceOS"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-2 border border-[#2E3E31] bg-[#0D120E] px-5 py-2.5 text-sm font-medium text-[#EDF1ED] transition hover:border-[#4E5A36] hover:bg-[#141C16] focus:outline-none focus:ring-2 focus:ring-[#849456]"
              >
                View GitHub
              </a>
            </div>

            <p className="mt-8 border-t border-[#1E2A21] pt-4 font-mono text-xs leading-relaxed text-[#637065]">
              Windows &amp; Linux · Local (llama.cpp) + Cloud · OpenAI-compatible · NVIDIA telemetry
              built-in (graceful fallback on non-NVIDIA systems)
            </p>
          </div>
        </section>

        {/* C0. Observe · Optimize · Protect Three Pillars (#pillars) */}
        <section id="pillars" className="scroll-mt-20 border-b border-[#1E2A21] py-12">
          <p className="font-mono text-xs uppercase tracking-[0.14em] text-[#849456]">
            Observe · Optimize · Protect
          </p>
          <div className="mt-5 grid grid-cols-1 gap-px border border-[#1E2A21] bg-[#1E2A21] md:grid-cols-3">
            {THREE_PILLARS.map((pillar) => (
              <div key={pillar.index} className="bg-[#0D120E] p-5">
                <span className="font-mono text-xs text-[#849456]">{pillar.index}</span>
                <h2 className="mt-2 text-lg font-medium text-[#EDF1ED]">{pillar.title}</h2>
                <p className="mt-2 text-sm leading-relaxed text-[#9CA89E]">{pillar.body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* C. How It Works (#how-it-works) */}
        <section id="how-it-works" className="scroll-mt-20 border-b border-[#1E2A21] py-16">
          <p className="font-mono text-xs uppercase tracking-[0.14em] text-[#849456]">
            HOW IT WORKS
          </p>
          <h2 className="mt-3 max-w-2xl text-2xl font-semibold tracking-tight text-[#EDF1ED] sm:text-3xl">
            Think of it as Google Maps for AI requests.
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-relaxed text-[#9CA89E] sm:text-base">
            Your AI requests need the right route. InferenceOS checks your local hardware and
            policies to decide whether your laptop or a cloud provider should handle each task.
          </p>

          {/* 3 Responsive Anodized ReflectiveCard Scenario Cards */}
          <div className="mt-8 grid grid-cols-1 gap-4 md:grid-cols-3">
            {SCENARIO_CARDS.map((card) => {
              const Icon = card.icon;
              return (
                <ReflectiveCard
                  key={card.title}
                  theme="dark"
                  tint="#9AB07A"
                  metalness={0.85}
                  roughness={0.42}
                  blurStrength={8}
                  shine={0.75}
                  glare={0.35}
                  warp={0.3}
                  bevel={2}
                  tiltStrength={8}
                  radius={12}
                  statusColor={card.statusColor}
                  webcam={false}
                  width="100%"
                  height={280}
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-2 font-mono text-xs text-[#A3B372]">
                      <Icon size={13} className="text-[#849456]" aria-hidden="true" />
                      {card.title}
                    </span>
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: card.statusColor }}
                      aria-hidden="true"
                    />
                  </div>
                  <div className="mt-4 border border-[#1E2A21] bg-[#060807]/70 px-3 py-2.5 font-mono text-xs text-[#EDF1ED]">
                    {card.prompt}
                  </div>
                  <div className="mt-auto pt-4">
                    <div className="font-mono text-xs text-[#A3B372]">{card.route}</div>
                    <p className="mt-2 text-sm leading-relaxed text-[#9CA89E]">{card.body}</p>
                  </div>
                </ReflectiveCard>
              );
            })}
          </div>

          {/* Animated Curved SVG Routing Diagram (horizontal desktop, vertical mobile) */}
          <div className="mt-8 border border-[#1E2A21] bg-[#0D120E] p-5 sm:p-6">
            <div className="flex flex-col items-stretch gap-3 md:flex-row md:items-center md:gap-0">
              <div className="border border-[#2E3E31] bg-[#141C16] px-4 py-3 text-center md:min-w-[190px]">
                <div className="text-xs font-medium text-[#EDF1ED]">Your App / Coding Agent</div>
                <div className="mt-0.5 font-mono text-[11px] text-[#637065]">OpenAI SDK /v1</div>
              </div>

              {/* Straight animated arrow: App -> InferenceOS */}
              <div className="flex justify-center md:hidden" aria-hidden="true">
                <span className="font-mono text-sm text-[#849456]">↓</span>
              </div>
              <svg
                className="hidden h-8 w-12 shrink-0 md:block"
                viewBox="0 0 48 32"
                fill="none"
                aria-hidden="true"
              >
                <path d="M0 16 H42" stroke="#2E3E31" strokeWidth="1.5" />
                <path d="M0 16 H42" stroke="#A3B372" strokeWidth="1.5" className="route-flow-line" />
                <path d="M38 11 L44 16 L38 21" stroke="#849456" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>

              <div className="border border-[#4E5A36] bg-[#143322] px-4 py-3 text-center md:min-w-[240px]">
                <div className="text-xs font-medium text-[#EDF1ED]">InferenceOS</div>
                <div className="mt-0.5 font-mono text-[11px] text-[#A3B372]">
                  (VRAM · Battery · Quota Guard)
                </div>
              </div>

              {/* Curved animated fork: InferenceOS -> Local / Cloud */}
              <div className="flex justify-center md:hidden" aria-hidden="true">
                <span className="font-mono text-sm text-[#849456]">↓</span>
              </div>
              <svg
                className="hidden h-[120px] w-16 shrink-0 md:block"
                viewBox="0 0 64 120"
                fill="none"
                aria-hidden="true"
              >
                {/* Upper branch base + animated flow */}
                <path d="M0 60 C24 60, 24 28, 56 28" stroke="#2E3E31" strokeWidth="1.5" />
                <path d="M0 60 C24 60, 24 28, 56 28" stroke="#4E9A68" strokeWidth="1.5" className="route-flow-line" />
                <path d="M51 23 L58 28 L51 33" stroke="#4E9A68" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                {/* Lower branch base + animated flow */}
                <path d="M0 60 C24 60, 24 92, 56 92" stroke="#2E3E31" strokeWidth="1.5" />
                <path d="M0 60 C24 60, 24 92, 56 92" stroke="#A3B372" strokeWidth="1.5" className="route-flow-line" />
                <path d="M51 87 L58 92 L51 97" stroke="#A3B372" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>

              <div className="flex flex-1 flex-col gap-3">
                <div className="border border-[#2E3E31] bg-[#141C16] px-4 py-3">
                  <div className="font-mono text-xs text-[#4E9A68]">Local AI</div>
                  <div className="font-mono text-[11px] text-[#637065]">
                    llama.cpp (RTX / CUDA telemetry)
                  </div>
                </div>
                <div className="border border-[#2E3E31] bg-[#141C16] px-4 py-3">
                  <div className="font-mono text-xs text-[#A3B372]">
                    Cloud AI · Groq · Gemini · OpenRouter · More providers coming soon
                  </div>
                  <div className="font-mono text-[11px] text-[#637065]">
                    Connect multiple cloud inference providers or any OpenAI-compatible endpoint.
                  </div>
                </div>
              </div>
            </div>
          </div>

          <p className="mt-6 text-sm font-medium text-[#EDF1ED]">
            One request. The right route. One OpenAI-compatible API.
          </p>
          <p className="mt-2 font-mono text-xs leading-relaxed text-[#637065]">
            Illustrative routing scenarios. Actual routing depends on your live hardware state,
            llama-server availability, and configured backends in inferenceos.yaml.
          </p>
        </section>

        {/* D. Install Locally & Probe Your API (#install) */}
        <section id="install" className="scroll-mt-20 border-b border-[#1E2A21] py-16">
          <p className="font-mono text-xs uppercase tracking-[0.12em] text-[#849456]">
            Install Locally &amp; Probe Your API
          </p>
          <h2 className="mt-2 text-2xl font-semibold tracking-tight text-[#EDF1ED]">
            From endpoint probing to hardware-aware routing.
          </h2>

          {/* 4-Step Strip */}
          <div className="mt-6 grid grid-cols-1 gap-px border border-[#1E2A21] bg-[#1E2A21] sm:grid-cols-2 lg:grid-cols-4">
            {WORKFLOW_STEPS.map((step) => (
              <div key={step.index} className="bg-[#0D120E] p-5">
                <span className="font-mono text-xs text-[#849456]">{step.index}</span>
                <h3 className="mt-2 text-base font-medium text-[#EDF1ED]">{step.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-[#9CA89E]">{step.body}</p>
              </div>
            ))}
          </div>

          {/* Interactive Terminal Block */}
          <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="flex flex-col border border-[#1E2A21] bg-[#0D120E]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E2A21] bg-[#141C16] px-2">
                <div className="flex items-center" role="tablist" aria-label="Operating system">
                  <Terminal size={13} className="mx-2 text-[#849456]" aria-hidden="true" />
                  {(["windows", "linux"] as OsTab[]).map((tab) => {
                    const active = osTab === tab;
                    return (
                      <button
                        key={tab}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setOsTab(tab)}
                        className={`px-3 py-2 font-mono text-xs transition ${
                          active
                            ? "border-b-2 border-[#849456] text-[#A3B372]"
                            : "text-[#9CA89E] hover:text-[#EDF1ED]"
                        }`}
                      >
                        {INSTALL_COMMANDS[tab].label}
                      </button>
                    );
                  })}
                </div>
                <button
                  type="button"
                  onClick={() => copyText("cli", INSTALL_COMMANDS[osTab].commands)}
                  className="inline-flex items-center gap-1.5 px-2 py-1 font-mono text-xs text-[#A3B372] transition hover:text-[#EDF1ED]"
                  aria-label="Copy CLI commands"
                >
                  {copiedId === "cli" ? <Check size={13} /> : <Copy size={13} />}
                  {copiedId === "cli" ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-[#EDF1ED]">
                <code>{INSTALL_COMMANDS[osTab].commands}</code>
              </pre>
            </div>

            <div className="flex flex-col border border-[#1E2A21] bg-[#0D120E]">
              <div className="flex items-center justify-between border-b border-[#1E2A21] bg-[#141C16] px-4 py-2">
                <span className="font-mono text-xs text-[#849456]">
                  Illustrative sample output
                </span>
                <span className="font-mono text-[11px] text-[#637065]">not live telemetry</span>
              </div>
              <pre className="overflow-x-auto p-4 font-mono text-[11px] leading-relaxed text-[#9CA89E]">
                <code>{SAMPLE_OUTPUT}</code>
              </pre>
            </div>
          </div>
        </section>

        {/* E. Live Local Trace Dashboard (#dashboard) */}
        <section id="dashboard" className="scroll-mt-20 border-b border-[#1E2A21] py-16">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <p className="font-mono text-xs uppercase tracking-[0.12em] text-[#849456]">
                Local Trace Dashboard
              </p>
              <h2 className="mt-2 text-2xl font-semibold tracking-tight text-[#EDF1ED]">
                Real hardware state &amp; SQLite WAL request traces.
              </h2>
            </div>
            <button
              type="button"
              onClick={loadLiveState}
              disabled={refreshing}
              className="inline-flex items-center gap-2 border border-[#2E3E31] bg-[#0D120E] px-3 py-1.5 font-mono text-xs text-[#EDF1ED] transition hover:border-[#4E5A36] hover:text-[#A3B372] disabled:opacity-60"
            >
              <RefreshCw size={13} className={refreshing ? "animate-spin" : ""} />
              Refresh gateway
            </button>
          </div>

          {/* Live Hardware Strip (real /telemetry/live when online; clearly labeled simulated preview offline) */}
          {gatewayState === "offline" && (
            <div className="mt-6 flex flex-wrap items-center justify-between gap-2 border border-[#4E5A36] bg-[#0D120E] px-4 py-2.5 font-mono text-xs">
              <span className="inline-flex items-center gap-2 text-[#A3B372]">
                <span className="h-1.5 w-1.5 rounded-full bg-[#849456]" aria-hidden="true" />
                SIMULATED DEMO PREVIEW — example numbers animating live (not live telemetry)
              </span>
              <span className="text-[11px] text-[#637065]">
                Run <span className="text-[#EDF1ED]">inferenceos up</span> locally for real hardware metrics
              </span>
            </div>
          )}

          <div className="mt-6 grid grid-cols-1 gap-px border border-[#1E2A21] bg-[#1E2A21] sm:grid-cols-3">
            <div className="bg-[#0D120E] px-4 py-3">
              <div className="flex items-center justify-between font-mono text-[11px] text-[#637065]">
                <span>{gatewayState === "offline" ? "VRAM FREE / TOTAL (DEMO)" : "VRAM FREE / TOTAL"}</span>
                {viewTelemetry && viewTelemetry.reserved_vram_mb > 0 && (
                  <span className="text-[#A3B372]">
                    {Math.round(viewTelemetry.reserved_vram_mb)} MB leased
                  </span>
                )}
              </div>
              {viewTelemetry?.nvml_available && viewTelemetry.vram_total_mb ? (
                <>
                  <div className="mt-1 font-mono text-sm text-[#EDF1ED]">
                    {Math.round(viewTelemetry.vram_free_mb ?? 0)} / {Math.round(viewTelemetry.vram_total_mb)} MB
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden bg-[#141C16]">
                    <div
                      className="h-full bg-[#4E9A68] transition-all duration-700"
                      style={{
                        width: `${Math.min(
                          100,
                          Math.max(
                            0,
                            ((viewTelemetry.vram_total_mb - (viewTelemetry.vram_free_mb ?? 0)) /
                              viewTelemetry.vram_total_mb) *
                              100
                          )
                        )}%`,
                      }}
                    />
                  </div>
                </>
              ) : (
                <div className="mt-1 font-mono text-sm text-[#9CA89E]">
                  CPU / Cloud-Only Mode
                </div>
              )}
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">POWER STATE</div>
              <div className="mt-1 font-mono text-sm text-[#EDF1ED]">
                {viewTelemetry?.ac_power === true ? (
                  <span className="text-[#4E9A68]">AC Power</span>
                ) : viewTelemetry?.ac_power === false ? (
                  <span className="text-[#A3B372]">Battery</span>
                ) : (
                  <span className="text-[#9CA89E]">AC / Desktop</span>
                )}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">LOCAL RUNTIME (LLAMA-SERVER)</div>
              <div className="mt-1 font-mono text-sm text-[#EDF1ED]">
                {viewTelemetry?.llama_healthy ? (
                  <span className="text-[#4E9A68]">
                    {gatewayState === "offline" ? "Demo · " : "Online · "}
                    {viewTelemetry.llama_free_slots ?? "?"} / {viewTelemetry.llama_total_slots ?? "?"} slots free
                  </span>
                ) : (
                  <span className="text-[#9CA89E]">Offline / Standby</span>
                )}
              </div>
            </div>
          </div>

          {/* 4 KPI Summary Cards */}
          <div className="mt-4 grid grid-cols-2 gap-px border border-[#1E2A21] bg-[#1E2A21] lg:grid-cols-4">
            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">LOCAL ROUTING %</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#4E9A68]">
                {viewAnalytics ? `${viewAnalytics.local_pct.toFixed(1)}%` : "0.0%"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">
                {viewAnalytics ? `${viewAnalytics.local_requests} / ${viewAnalytics.total_requests} req` : "0 / 0 req"}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">FAILOVER SURVIVAL</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#A3B372]">
                {viewAnalytics ? `${viewAnalytics.failover_survival_pct.toFixed(1)}%` : "0.0%"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">
                {viewAnalytics ? `${viewAnalytics.failover_survived} / ${viewAnalytics.failover_attempts} survived` : "0 / 0 survived"}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">MEDIAN TTFT</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#EDF1ED]">
                {viewAnalytics?.median_ttft_ms != null ? `${viewAnalytics.median_ttft_ms.toFixed(0)} ms` : "—"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">
                {gatewayState === "offline" ? "simulated sample" : "trailing 24h"}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">24H ERRORS</div>
              <div
                className={`mt-1 font-mono text-xl font-medium ${
                  (viewAnalytics?.total_errors ?? 0) > 0 ? "text-[#B85C4F]" : "text-[#EDF1ED]"
                }`}
              >
                {viewAnalytics?.total_errors ?? 0}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">429 / 503 / stream errors</div>
            </div>
          </div>

          {/* 2 Pure-CSS Breakdown Panels */}
          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="border border-[#1E2A21] bg-[#0D120E]">
              <div className="border-b border-[#1E2A21] bg-[#141C16] px-4 py-2.5 font-mono text-xs text-[#EDF1ED]">
                Why Requests Spilled to Cloud
              </div>
              <div className="space-y-3 p-4">
                {viewAnalytics && Object.keys(viewAnalytics.guard_rejections).length > 0 ? (
                  (() => {
                    const entries = Object.entries(viewAnalytics.guard_rejections);
                    const maxCount = Math.max(...entries.map(([, c]) => c), 1);
                    return entries.map(([code, count]) => (
                      <div key={code}>
                        <div className="flex justify-between font-mono text-xs">
                          <span className="text-[#A3B372]">{code}</span>
                          <span className="text-[#9CA89E]">{count}</span>
                        </div>
                        <div className="mt-1 h-1.5 w-full bg-[#141C16]">
                          <div
                            className="h-full bg-[#849456] transition-all duration-700"
                            style={{ width: `${Math.round((count / maxCount) * 100)}%` }}
                          />
                        </div>
                      </div>
                    ));
                  })()
                ) : (
                  <p className="font-mono text-xs text-[#637065]">No guard rejections recorded in the last 24h.</p>
                )}
              </div>
            </div>

            <div className="border border-[#1E2A21] bg-[#0D120E]">
              <div className="border-b border-[#1E2A21] bg-[#141C16] px-4 py-2.5 font-mono text-xs text-[#EDF1ED]">
                Backend Latency Comparison
              </div>
              {viewAnalytics && viewAnalytics.backend_latency.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[#1E2A21] text-[11px] text-[#637065]">
                        <th className="px-4 py-2 font-normal">Backend / Model</th>
                        <th className="px-4 py-2 font-normal">Reqs</th>
                        <th className="px-4 py-2 font-normal">P50 TTFT</th>
                        <th className="px-4 py-2 font-normal">P95 TTFT</th>
                        <th className="px-4 py-2 font-normal">P50 TPOT</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2A21]">
                      {viewAnalytics.backend_latency.map((row) => (
                        <tr key={`${row.selected_backend}:${row.selected_model}`}>
                          <td className="px-4 py-2 text-[#A3B372]">
                            {row.selected_backend}:{row.selected_model}
                          </td>
                          <td className="px-4 py-2 text-[#EDF1ED]">{row.count}</td>
                          <td className="px-4 py-2 text-[#EDF1ED]">
                            {row.p50_ttft_ms != null ? `${row.p50_ttft_ms} ms` : "—"}
                          </td>
                          <td className="px-4 py-2 text-[#9CA89E]">
                            {row.p95_ttft_ms != null ? `${row.p95_ttft_ms} ms` : "—"}
                          </td>
                          <td className="px-4 py-2 text-[#9CA89E]">
                            {row.p50_tpot_ms != null ? `${row.p50_tpot_ms} ms` : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="p-4 font-mono text-xs text-[#637065]">
                  No latency samples recorded yet.
                </div>
              )}
            </div>
          </div>

          <div className="mt-4 border border-[#1E2A21] bg-[#0D120E]">
            <div className="flex items-center justify-between border-b border-[#1E2A21] bg-[#141C16] px-4 py-2.5">
              <span className="font-mono text-xs text-[#EDF1ED]">
                Recent Routing Traces (/api/v1/traces)
              </span>
              <span className="font-mono text-[11px] text-[#637065]">
                {gatewayState === "online" ? `${traces.length} recorded` : "simulated preview"}
              </span>
            </div>

            {viewTraces.length === 0 ? (
              <div className="p-6 font-mono text-xs text-[#9CA89E]">
                No local traces yet — run inferenceos up or pytest to inspect live routing decisions.
              </div>
            ) : (
              <div>
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[680px] border-collapse text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[#1E2A21] text-[11px] text-[#637065]">
                        <th className="px-4 py-2 font-normal">Trace ID</th>
                        <th className="px-4 py-2 font-normal">Selected</th>
                        <th className="px-4 py-2 font-normal">Reason</th>
                        <th className="px-4 py-2 font-normal">VRAM Free</th>
                        <th className="px-4 py-2 font-normal">TTFT</th>
                        <th className="px-4 py-2 font-normal">Fallbacks</th>
                        <th className="px-4 py-2 font-normal">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2A21]">
                      {viewTraces.map((t) => {
                        const isOpen = expandedTraceId === t.trace_id;
                        return (
                          <React.Fragment key={t.trace_id}>
                            <tr
                              onClick={() => (gatewayState === "online" ? toggleTraceExplain(t.trace_id) : undefined)}
                              className={gatewayState === "online" ? "cursor-pointer hover:bg-[#141C16]" : "hover:bg-[#141C16]"}
                              title="Click to expand Performance Autopilot diagnosis"
                            >
                              <td className="px-4 py-2.5 text-[#9CA89E]">
                                {gatewayState === "online" && (
                                  <span className="mr-1.5 text-[#849456]">{isOpen ? "▾" : "▸"}</span>
                                )}
                                {t.trace_id.slice(0, 10)}
                              </td>
                              <td className="px-4 py-2.5 text-[#A3B372]">
                                {t.selected_backend}:{t.selected_model}
                              </td>
                              <td className="max-w-xs truncate px-4 py-2.5 text-[#9CA89E]" title={t.decision_reason}>
                                {t.decision_reason}
                              </td>
                              <td className="px-4 py-2.5 text-[#EDF1ED]">
                                {t.vram_free_mb != null ? `${Math.round(t.vram_free_mb)} MB` : "—"}
                              </td>
                              <td className="px-4 py-2.5 text-[#EDF1ED]">
                                {t.ttft_ms != null ? `${t.ttft_ms.toFixed(0)} ms` : "—"}
                              </td>
                              <td className="px-4 py-2.5 text-[#EDF1ED]">{t.fallback_count}</td>
                              <td className="px-4 py-2.5">
                                <span className={t.status === "ok" ? "text-[#4E9A68]" : "text-[#B85C4F]"}>
                                  {t.request_status || t.status}
                                  {t.error_code ? ` (${t.error_code})` : ""}
                                </span>
                              </td>
                            </tr>
                            {isOpen && gatewayState === "online" && (
                              <tr>
                                <td colSpan={7} className="p-0">
                                  {explainLoadingId === t.trace_id ? (
                                    <div className="border-t border-[#1E2A21] bg-[#060807] p-4 font-mono text-xs text-[#9CA89E]">
                                      Running explain_trace()...
                                    </div>
                                  ) : traceExplanations[t.trace_id] ? (
                                    <DiagnosisPanel diagnosis={traceExplanations[t.trace_id]} />
                                  ) : (
                                    <div className="border-t border-[#1E2A21] bg-[#060807] p-4 font-mono text-xs text-[#B85C4F]">
                                      Unable to load trace diagnosis.
                                    </div>
                                  )}
                                </td>
                              </tr>
                            )}
                          </React.Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {gatewayState === "offline" && (
                  <DiagnosisPanel diagnosis={SAMPLE_DIAGNOSIS} isSample />
                )}
              </div>
            )}
          </div>
        </section>

        {/* F. SDK & Coding Agent Configs */}
        <section id="sdk" className="scroll-mt-20 py-16">
          <div className="grid grid-cols-1 gap-8 lg:grid-cols-2 lg:items-start">
            <div>
              <p className="font-mono text-xs uppercase tracking-[0.12em] text-[#849456]">
                OpenAI-Compatible Ingress
              </p>
              <h2 className="mt-2 text-2xl font-semibold tracking-tight text-[#EDF1ED]">
                Drop-in endpoint with explainable routing headers.
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-[#9CA89E]">
                Every response includes{" "}
                <code className="text-[#A3B372]">X-InferenceOS-Trace-Id</code>,{" "}
                <code className="text-[#A3B372]">X-InferenceOS-Selected</code>,{" "}
                <code className="text-[#A3B372]">X-InferenceOS-Reason</code>, and{" "}
                <code className="text-[#A3B372]">X-InferenceOS-VRAM-Free-MB</code>. Failover runs
                strictly before the first streamed token—never fake mid-stream continuation.
              </p>
              <div className="mt-6 flex flex-wrap gap-3">
                <a
                  href="#install"
                  className="inline-flex items-center gap-2 border border-[#296B46] bg-[#1F5436] px-4 py-2 text-sm font-medium text-[#EDF1ED] transition hover:bg-[#296B46]"
                >
                  Start Local Gateway
                </a>
                <Link
                  href="/chat"
                  className="inline-flex items-center gap-2 border border-[#2E3E31] bg-[#0D120E] px-4 py-2 text-sm font-medium text-[#EDF1ED] transition hover:border-[#4E5A36] hover:text-[#A3B372]"
                >
                  Open Chat Console
                </Link>
              </div>
            </div>

            <div className="space-y-4">
              <LocalInstallCard />

              <div className="border border-[#1E2A21] bg-[#0D120E]">
                <div className="flex items-center justify-between border-b border-[#1E2A21] bg-[#141C16] px-4 py-2">
                  <span className="font-mono text-xs text-[#9CA89E]">python (openai sdk)</span>
                  <button
                    type="button"
                    onClick={() => copyText("python", PYTHON_SNIPPET)}
                    className="inline-flex items-center gap-1.5 font-mono text-xs text-[#A3B372] transition hover:text-[#EDF1ED]"
                    aria-label="Copy Python SDK snippet"
                  >
                    {copiedId === "python" ? <Check size={13} /> : <Copy size={13} />}
                    {copiedId === "python" ? "Copied" : "Copy"}
                  </button>
                </div>
                <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-[#EDF1ED]">
                  <code>{PYTHON_SNIPPET}</code>
                </pre>
              </div>

              <div className="border border-[#1E2A21] bg-[#0D120E]">
                <div className="flex items-center justify-between border-b border-[#1E2A21] bg-[#141C16] px-2">
                  <div className="flex" role="tablist" aria-label="IDE config format">
                    {(["cline", "continue", "opencode"] as const).map((tab) => (
                      <button
                        key={tab}
                        type="button"
                        role="tab"
                        aria-selected={ideTab === tab}
                        onClick={() => setIdeTab(tab)}
                        className={`px-3 py-2 font-mono text-xs transition ${
                          ideTab === tab
                            ? "border-b-2 border-[#849456] text-[#A3B372]"
                            : "text-[#9CA89E] hover:text-[#EDF1ED]"
                        }`}
                      >
                        {IDE_SNIPPETS[tab].label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => copyText("ide", IDE_SNIPPETS[ideTab].code)}
                    className="inline-flex items-center gap-1.5 px-2 font-mono text-xs text-[#A3B372] transition hover:text-[#EDF1ED]"
                    aria-label="Copy IDE config snippet"
                  >
                    {copiedId === "ide" ? <Check size={13} /> : <Copy size={13} />}
                    {copiedId === "ide" ? "Copied" : "Copy"}
                  </button>
                </div>
                <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-[#EDF1ED]">
                  <code>{IDE_SNIPPETS[ideTab].code}</code>
                </pre>
              </div>
            </div>
          </div>
        </section>
        {/* G. Public Roadmap & Security Architecture (#roadmap) */}
        <section id="roadmap" className="scroll-mt-20 border-t border-[#1E2A21] py-16">
          <p className="font-mono text-xs uppercase tracking-[0.14em] text-[#849456]">
            PUBLIC ROADMAP · OPEN FOR CONTRIBUTORS
          </p>
          <h2 className="mt-3 max-w-3xl text-2xl font-semibold tracking-tight text-[#EDF1ED] sm:text-3xl">
            Built for local control. Engineered next for confidential routing.
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-relaxed text-[#9CA89E] sm:text-base">
            InferenceOS starts as a hardware-aware local + cloud router—and is evolving into a
            policy-aware gateway that keeps secrets from ever leaving your machine.
          </p>

          {/* 3-Column Release Roadmap Grid */}
          <div className="mt-8 grid grid-cols-1 gap-4 lg:grid-cols-3">
            {/* v0.1.0 — LIVE NOW */}
            <div className="flex flex-col border border-[#1E2A21] bg-[#0D120E] p-5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs font-medium text-[#EDF1ED]">v0.1.0</span>
                <span className="inline-flex items-center gap-1.5 font-mono text-[11px] text-[#4E9A68]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#4E9A68]" aria-hidden="true" />
                  LIVE NOW
                </span>
              </div>
              <h3 className="mt-3 text-base font-medium text-[#EDF1ED]">
                Core Gateway + Performance Autopilot
              </h3>
              <ul className="mt-3 space-y-2 text-sm leading-relaxed text-[#9CA89E]">
                <li>• Live NVIDIA VRAM, AC/battery &amp; llama.cpp slot telemetry</li>
                <li>• Deterministic explain_trace() with mutually exclusive stage timings</li>
                <li>• SQLite WAL traces, analytics dashboard &amp; doctor / probe / explain CLI</li>
                <li>• Pre-token cloud failover (Groq, Gemini, OpenRouter, Inception Labs)</li>
              </ul>
            </div>

            {/* v0.2.0 — NEXT · OPEN FOR CONTRIBUTORS */}
            <div className="flex flex-col border border-[#4E5A36] bg-[#0D120E] p-5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs font-medium text-[#EDF1ED]">v0.2.0</span>
                <span className="inline-flex items-center gap-1.5 font-mono text-[11px] text-[#A3B372]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#A3B372]" aria-hidden="true" />
                  NEXT · OPEN FOR CONTRIBUTORS
                </span>
              </div>
              <h3 className="mt-3 text-base font-medium text-[#EDF1ED]">
                Secret Firewall + Confidential Routing + Loop Guard
              </h3>
              <ul className="mt-3 space-y-2 text-sm leading-relaxed text-[#9CA89E]">
                <li>• Pure-Python pre-routing scanner (regex + entropy, sub-5ms target)</li>
                <li>• Policy actions: reroute_local, redact, or block (fail-closed local)</li>
                <li>• Repeated tool-failure Loop Guard with smart escalation</li>
                <li>• Zero-secret SQLite audit logs &amp; offline pytest recall/latency benchmark</li>
              </ul>
            </div>

            {/* v0.3.0 — PLANNED */}
            <div className="flex flex-col border border-[#1E2A21] bg-[#0D120E] p-5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs font-medium text-[#EDF1ED]">v0.3.0</span>
                <span className="inline-flex items-center gap-1.5 font-mono text-[11px] text-[#637065]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#637065]" aria-hidden="true" />
                  PLANNED
                </span>
              </div>
              <h3 className="mt-3 text-base font-medium text-[#EDF1ED]">
                Ecosystem + Hardware Telemetry + Model Lifecycle
              </h3>
              <ul className="mt-3 space-y-2 text-sm leading-relaxed text-[#9CA89E]">
                <li>• Cloud provider ecosystem expansion (more providers coming soon)</li>
                <li>• Apple Silicon (Metal) &amp; Linux AMD (rocm-smi) telemetry</li>
                <li>• Ollama slot adapter, Anthropic /v1/messages ingress &amp; idle warm-pool lifecycle</li>
              </ul>
            </div>
          </div>

          {/* v0.2.0 Architecture Preview Strip */}
          <div className="mt-6 border border-[#1E2A21] bg-[#0D120E]">
            <div className="border-b border-[#1E2A21] bg-[#141C16] px-4 py-2 font-mono text-[11px] uppercase tracking-[0.12em] text-[#849456]">
              v0.2.0 Architecture Preview — Confidential Routing Flow
            </div>
            <div className="p-5 sm:p-6">
              <div className="flex flex-col items-stretch gap-3 lg:flex-row lg:items-center lg:gap-0">
                <div className="border border-[#2E3E31] bg-[#141C16] px-4 py-3 text-center lg:min-w-[155px]">
                  <div className="font-mono text-xs text-[#EDF1ED]">Incoming Request</div>
                </div>

                <div className="flex justify-center text-[#849456] lg:px-2.5" aria-hidden="true">
                  <span className="font-mono text-sm lg:hidden">↓</span>
                  <span className="hidden font-mono text-sm lg:inline">→</span>
                </div>

                <div className="border border-[#4E5A36] bg-[#141C16] px-4 py-3 text-center lg:min-w-[195px]">
                  <div className="font-mono text-xs text-[#A3B372]">Secret Firewall</div>
                  <div className="mt-0.5 font-mono text-[11px] text-[#637065]">Regex + Entropy</div>
                </div>

                <div className="flex justify-center text-[#849456] lg:px-2.5" aria-hidden="true">
                  <span className="font-mono text-sm lg:hidden">↓</span>
                  <span className="hidden font-mono text-sm lg:inline">→</span>
                </div>

                <div className="border border-[#2E3E31] bg-[#143322] px-4 py-3 text-center lg:min-w-[140px]">
                  <div className="font-mono text-xs text-[#EDF1ED]">Policy Engine</div>
                </div>

                <div className="flex justify-center text-[#849456] lg:px-2.5" aria-hidden="true">
                  <span className="font-mono text-sm lg:hidden">↓</span>
                  <span className="hidden font-mono text-sm lg:inline">→</span>
                </div>

                <div className="flex flex-1 flex-col gap-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 border border-[#2E3E31] bg-[#141C16] px-3.5 py-2 font-mono text-xs">
                    <span className="text-[#A3B372]">Sensitive → Force Local LLM (llama.cpp)</span>
                    <span className="text-[11px] text-[#637065]">Fail-closed if offline</span>
                  </div>
                  <div className="border border-[#2E3E31] bg-[#141C16] px-3.5 py-2 font-mono text-xs text-[#4E9A68]">
                    Non-Sensitive → Hardware + Cloud Router
                  </div>
                  <div className="border border-[#2E3E31] bg-[#141C16] px-3.5 py-2 font-mono text-xs text-[#B85C4F]">
                    Violation → Block (403 · Zero Egress)
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Contributor Callout Bar */}
          <div className="mt-6 flex flex-col gap-4 border border-[#1E2A21] bg-[#0D120E] p-5 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h3 className="text-base font-medium text-[#EDF1ED]">
                Help build v0.2.0 in the open.
              </h3>
              <p className="mt-1 text-sm text-[#9CA89E]">
                Looking for contributors on secret detection benchmarks, Apple Silicon / AMD ROCm
                telemetry, Ollama adapters, and Anthropic ingress. Apache 2.0.
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap gap-3">
              <a
                href="https://github.com/Amoghhosamane/InferenceOS/issues"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-2 border border-[#296B46] bg-[#1F5436] px-4 py-2 text-xs font-medium text-[#EDF1ED] transition hover:bg-[#296B46]"
              >
                Explore Good First Issues
              </a>
              <a
                href="https://github.com/Amoghhosamane/InferenceOS"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-2 border border-[#2E3E31] bg-[#141C16] px-4 py-2 text-xs font-medium text-[#EDF1ED] transition hover:border-[#4E5A36] hover:text-[#A3B372]"
              >
                Star on GitHub
              </a>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-[#1E2A21] py-6">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-4 font-mono text-xs text-[#637065] sm:px-6 lg:px-8">
          <span>InferenceOS v0.1.0 · Local-first hardware-aware inference routing</span>
          <span>SQLite WAL · Zero mandatory cloud services</span>
        </div>
      </footer>
    </div>
  );
}
