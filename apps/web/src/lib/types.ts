export interface ModelMetadata {
  id: string;
  name: string;
  provider: "groq" | "gemini" | "openrouter" | "inception" | "vllm" | "mock";
  free_tier: boolean;
  context_length: number;
  description: string;
  is_available: boolean;
  pricing_status: "verified_free" | "promotional_trial" | "unknown" | "paid";
}

export interface ChatMessage {
  id?: string;
  role: "system" | "user" | "assistant";
  content: string;
  model?: string;
  provider?: string;
  latency_ms?: number;
  time_to_first_token_ms?: number;
  created_at?: number;
  error?: string;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  model: string;
  messages?: ChatMessage[];
}

export interface StreamChunk {
  id: string;
  model: string;
  provider: string;
  delta: {
    content?: string;
    finish_reason?: string;
  };
  usage?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
  };
  time_to_first_token_ms?: number;
  error?: string;
  fallback_used?: boolean;
  original_model?: string;
}

export interface MetricsSummary {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  p50_ttft_ms: number;
  provider_breakdown: Record<string, {
    requests: number;
    errors: number;
    avg_latency_ms: number;
    tokens?: number;
    circuit_state?: string;
  }>;
  model_breakdown?: Record<string, {
    provider: string;
    requests: number;
    errors: number;
    avg_latency_ms: number;
    p50_latency_ms: number;
    p95_latency_ms: number;
    p50_ttft_ms: number;
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  }>;
  total_tokens?: number;
  fallbacks_triggered?: number;
  circuit_breakers?: Record<string, string>;
  active_mock_mode: boolean;
  sample_size: number;
  timeframe: string;
}

export interface TraceRejection {
  backend: string;
  model: string;
  code: string;
  reason: string;
}

export interface RouteTrace {
  trace_id: string;
  created_at: number;
  requested_model: string;
  selected_backend: string;
  fallback_backend?: string | null;
  selected_model: string;
  model_name?: string | null;
  decision_reason: string;
  rejections: TraceRejection[];
  request_status?: string | null;
  local_skipped_reason?: string | null;
  cache_status?: string | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  route_ms?: number | null;
  queue_wait_ms?: number | null;
  prefill_ms?: number | null;
  decode_ms?: number | null;
  request_total_ms?: number | null;
  vram_free_mb: number | null;
  vram_required_mb?: number | null;
  ac_power: boolean | null;
  on_battery?: boolean | null;
  slots_busy?: number | null;
  slots_total?: number | null;
  failover_attempts?: number | null;
  ttft_ms: number | null;
  tpot_ms: number | null;
  fallback_count: number;
  status: string;
  error_code: string | null;
}

export interface TraceBottleneck {
  cause: string;
  confidence: "high" | "medium" | "low";
  evidence: string[];
  recommendation: string;
}

export interface TraceExplanation {
  trace_id: string;
  selected_backend: string;
  fallback_backend?: string | null;
  model_name?: string | null;
  request_status?: string | null;
  cache_status?: string | null;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  summary: string;
  observed_facts: string[];
  stages_ms: {
    route_ms: number;
    queue_wait_ms: number;
    prefill_ms: number;
    decode_ms: number;
    request_total_ms: number;
  };
  cumulative_metrics: {
    ttft_ms: number | null;
  };
  bottlenecks: TraceBottleneck[];
}

export interface LiveTelemetry {
  vram_free_mb: number | null;
  vram_total_mb: number | null;
  nvml_available: boolean;
  gpu_source?: string;
  ac_power: boolean | null;
  llama_healthy: boolean;
  llama_free_slots: number | null;
  llama_total_slots: number | null;
  reserved_vram_mb: number;
  updated_at: number;
}

export interface AnalyticsSummary {
  hours: number;
  total_requests: number;
  local_requests: number;
  cloud_requests: number;
  local_pct: number;
  failover_attempts: number;
  failover_survived: number;
  failover_survival_pct: number;
  median_ttft_ms: number | null;
  total_errors: number;
  guard_rejections: Record<string, number>;
  backend_latency: Array<{
    selected_backend: string;
    selected_model: string;
    count: number;
    p50_ttft_ms: number | null;
    p95_ttft_ms: number | null;
    p50_tpot_ms: number | null;
  }>;
  error_breakdown: Array<{
    selected_backend: string;
    error_code: string;
    count: number;
  }>;
}

export interface HardwareStatus {
  snapshot: {
    updated_at: number;
    age_ms: number | null;
    stale: boolean;
    reserved_vram_mb: number;
    active_leases: number;
    ac_power: boolean | null;
    gpu: {
      available: boolean;
      source: string;
      name: string | null;
      vram_free_mb: number | null;
      vram_total_mb: number | null;
      vram_used_mb: number | null;
      temperature_c: number | null;
      utilization_pct: number | null;
      error: string | null;
    };
    llama_server: {
      healthy: boolean;
      models: string[];
      slots_total: number | null;
      slots_free: number | null;
      error: string | null;
    };
  };
  required_vram_mb: number;
  free_only: boolean;
  require_ac_for_local: boolean;
  route_preview: {
    selected_backend: string;
    selected_model: string;
    reason: string;
    rejections: TraceRejection[];
  };
}
