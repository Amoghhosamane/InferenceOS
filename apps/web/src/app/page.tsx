"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, Cloud, Copy, Cpu, RefreshCw, Terminal } from "lucide-react";
import PixelBlast from "@/components/PixelBlast";
import ReflectiveCard from "@/components/ReflectiveCard";
import { fetchAnalyticsSummary, fetchLiveTelemetry, fetchTraces } from "@/lib/api";
import { AnalyticsSummary, LiveTelemetry, RouteTrace } from "@/lib/types";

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
    messages=[{"role": "user", "content": "Explain SQLite WAL mode concisely."}],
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

export default function HomePage() {
  const [osTab, setOsTab] = useState<OsTab>("windows");
  const [ideTab, setIdeTab] = useState<IdeTab>("cline");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [traces, setTraces] = useState<RouteTrace[]>([]);
  const [telemetry, setTelemetry] = useState<LiveTelemetry | null>(null);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [gatewayState, setGatewayState] = useState<"loading" | "online" | "offline">("loading");
  const [refreshing, setRefreshing] = useState(false);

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
          </div>
          <nav className="flex items-center gap-4 text-xs text-[#9CA89E] sm:gap-6">
            <a href="#how-it-works" className="hidden transition hover:text-[#A3B372] sm:inline">
              How It Works
            </a>
            <a href="#install" className="transition hover:text-[#A3B372]">
              Install
            </a>
            <a href="#dashboard" className="transition hover:text-[#A3B372]">
              Dashboard
            </a>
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
              Your AI inference. Your hardware. Your control.
            </h1>
            <p className="mt-5 max-w-2xl text-base leading-relaxed text-[#9CA89E] sm:text-lg">
              Hardware-aware local and cloud inference routing for AI developers and coding agents.
              Probe your local or OpenAI-compatible endpoints for streaming, tool-call reliability,
              and latency—then route every request across your GPU and cloud fallbacks automatically.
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

          {/* Live Hardware Strip (polls /telemetry/live every 5s) */}
          {gatewayState === "offline" && (
            <div className="mt-6 border border-[#B85C4F]/50 bg-[#0D120E] px-4 py-3 font-mono text-xs text-[#B85C4F]">
              Gateway offline at http://127.0.0.1:8787 — start it with{" "}
              <span className="text-[#EDF1ED]">inferenceos up</span> to enable live telemetry.
            </div>
          )}

          <div className="mt-6 grid grid-cols-1 gap-px border border-[#1E2A21] bg-[#1E2A21] sm:grid-cols-3">
            <div className="bg-[#0D120E] px-4 py-3">
              <div className="flex items-center justify-between font-mono text-[11px] text-[#637065]">
                <span>VRAM FREE / TOTAL</span>
                {telemetry && telemetry.reserved_vram_mb > 0 && (
                  <span className="text-[#A3B372]">
                    {Math.round(telemetry.reserved_vram_mb)} MB leased
                  </span>
                )}
              </div>
              {telemetry?.nvml_available && telemetry.vram_total_mb ? (
                <>
                  <div className="mt-1 font-mono text-sm text-[#EDF1ED]">
                    {Math.round(telemetry.vram_free_mb ?? 0)} / {Math.round(telemetry.vram_total_mb)} MB
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden bg-[#141C16]">
                    <div
                      className="h-full bg-[#4E9A68] transition-all"
                      style={{
                        width: `${Math.min(
                          100,
                          Math.max(
                            0,
                            ((telemetry.vram_total_mb - (telemetry.vram_free_mb ?? 0)) /
                              telemetry.vram_total_mb) *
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
                {telemetry?.ac_power === true ? (
                  <span className="text-[#4E9A68]">AC Power</span>
                ) : telemetry?.ac_power === false ? (
                  <span className="text-[#A3B372]">Battery</span>
                ) : (
                  <span className="text-[#9CA89E]">Unknown</span>
                )}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">LOCAL RUNTIME (LLAMA-SERVER)</div>
              <div className="mt-1 font-mono text-sm text-[#EDF1ED]">
                {telemetry?.llama_healthy ? (
                  <span className="text-[#4E9A68]">
                    Online · {telemetry.llama_free_slots ?? "?"} / {telemetry.llama_total_slots ?? "?"} slots free
                  </span>
                ) : (
                  <span className="text-[#9CA89E]">Offline / Standby</span>
                )}
              </div>
            </div>
          </div>

          {/* 4 KPI Summary Cards (from /analytics/summary?hours=24) */}
          <div className="mt-4 grid grid-cols-2 gap-px border border-[#1E2A21] bg-[#1E2A21] lg:grid-cols-4">
            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">LOCAL ROUTING %</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#4E9A68]">
                {analytics ? `${analytics.local_pct.toFixed(1)}%` : "0.0%"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">
                {analytics ? `${analytics.local_requests} / ${analytics.total_requests} req` : "0 / 0 req"}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">FAILOVER SURVIVAL</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#A3B372]">
                {analytics ? `${analytics.failover_survival_pct.toFixed(1)}%` : "0.0%"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">
                {analytics ? `${analytics.failover_survived} / ${analytics.failover_attempts} survived` : "0 / 0 survived"}
              </div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">MEDIAN TTFT</div>
              <div className="mt-1 font-mono text-xl font-medium text-[#EDF1ED]">
                {analytics?.median_ttft_ms != null ? `${analytics.median_ttft_ms.toFixed(0)} ms` : "—"}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-[#637065]">trailing 24h</div>
            </div>

            <div className="bg-[#0D120E] px-4 py-3">
              <div className="font-mono text-[11px] text-[#637065]">24H ERRORS</div>
              <div
                className={`mt-1 font-mono text-xl font-medium ${
                  (analytics?.total_errors ?? 0) > 0 ? "text-[#B85C4F]" : "text-[#EDF1ED]"
                }`}
              >
                {analytics?.total_errors ?? 0}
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
                {analytics && Object.keys(analytics.guard_rejections).length > 0 ? (
                  (() => {
                    const entries = Object.entries(analytics.guard_rejections);
                    const maxCount = Math.max(...entries.map(([, c]) => c), 1);
                    return entries.map(([code, count]) => (
                      <div key={code}>
                        <div className="flex justify-between font-mono text-xs">
                          <span className="text-[#A3B372]">{code}</span>
                          <span className="text-[#9CA89E]">{count}</span>
                        </div>
                        <div className="mt-1 h-1.5 w-full bg-[#141C16]">
                          <div
                            className="h-full bg-[#849456]"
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
              {analytics && analytics.backend_latency.length > 0 ? (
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
                      {analytics.backend_latency.map((row) => (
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
                {gatewayState === "online" ? `${traces.length} recorded` : "gateway unreachable"}
              </span>
            </div>

            {gatewayState === "offline" || traces.length === 0 ? (
              <div className="p-6 font-mono text-xs text-[#9CA89E]">
                No local traces yet — run inferenceos up or pytest to inspect routing decisions.
              </div>
            ) : (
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
                    {traces.map((t) => (
                      <tr key={t.trace_id} className="hover:bg-[#141C16]">
                        <td className="px-4 py-2.5 text-[#9CA89E]">{t.trace_id.slice(0, 8)}</td>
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
                            {t.status}
                            {t.error_code ? ` (${t.error_code})` : ""}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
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
