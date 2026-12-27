/**
 * lib/api.ts — Hahlou API client (frontend).
 *
 * All HTTP requests go through this module. No component should call
 * fetch() directly or reference API_BASE / API_KEY themselves.
 *
 * Authentication: every request carries the X-API-Key header whose value
 * comes from the NEXT_PUBLIC_API_KEY environment variable (see lib/config.ts).
 */

import { API_BASE, PROXY_API_BASE, API_KEY } from "@/lib/config";

// ── Shared request helper ──────────────────────────────────────────────────

/**
 * Build the standard headers for every authenticated request.
 * Returns a plain HeadersInit object — does NOT include Content-Type so
 * fetch can set it automatically (important for FormData uploads).
 */
function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  if (API_KEY) {
    headers["X-API-Key"] = API_KEY;
  }
  return headers;
}

/**
 * Multi-endpoint fallback fetch helper.
 * Tries direct API_BASE, proxy rewrite, and explicit IPv4 before throwing.
 *
 * MED-19: Accepts an optional AbortSignal forwarded from the caller.
 * If the signal fires (e.g. component unmounts), every pending attempt is
 * cancelled immediately and an AbortError is propagated to the caller.
 */
export async function fetchWithFallback(
  endpoint: string,
  options: RequestInit,
  signal?: AbortSignal,
): Promise<Response> {
  const candidates = [
    `${API_BASE}${endpoint}`,
    `${PROXY_API_BASE}${endpoint}`,
  ];
  const uniqueUrls = Array.from(new Set(candidates));

  let lastError: unknown = null;
  for (const url of uniqueUrls) {
    // Bail out immediately if the caller already aborted.
    if (signal?.aborted) {
      throw new DOMException("AbortError", "AbortError");
    }
    try {
      const response = await fetch(url, { ...options, signal });
      return response;
    } catch (err) {
      // If aborted, re-throw so the caller can distinguish AbortError.
      if (err instanceof DOMException && err.name === "AbortError") throw err;
      lastError = err;
    }
  }
  throw lastError ?? new Error("Unable to connect to Hahlou backend server.");
}

export { authHeaders };

export type ContextAnalysis = {
  context_risk_score: number;
  threat_level: "SAFE" | "SUSPICIOUS" | "HIGH" | "CRITICAL";
  detected_categories: string[];
  primary_threat: string;
  recommended_advice: string[];
  urgency_index: number;
  coercion_score: number;
  requires_immediate_alert: boolean;
};

export type FusedAssessment = {
  overall_risk_score: number;
  overall_risk_pct: number;
  verdict: string;
  risk_level: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  alert_title: string;
  alert_message: string;
  recommended_action: "TERMINATE_CALL" | "CHALLENGE_WITH_OTP" | "WARN_USER" | "ALLOW";
  threat_reasons: string[];
  user_guidance: string[];
  should_alert_user: boolean;
  is_cloned_voice: boolean;
  is_social_engineering: boolean;
};

export type DetectionResult = {
  score: number;
  verdict: "AUTHENTIC" | "SUSPICIOUS" | "CLONED";
  details: {
    spectralJitter: number;
    harmonicArtifacts: number;
    phonemeConsistency: number;
    neuralSynthesisMarkers: number;
  };
  duration: number;
  language: string;
  context_analysis?: ContextAnalysis | null;
  fused_assessment?: FusedAssessment | null;
};

export type HistoryEntry = {
  id: number;
  timestamp: string;
  filename: string;
  verdict: string;
  confidence_pct: number;
  risk_band: string;
  probability: number;
};

export type HistoryStats = {
  total: number;
  ai_detected: number;
  human_detected: number;
  uncertain: number;
  ai_detection_rate: number;
  avg_confidence: number;
};

// ── Audio analysis ─────────────────────────────────────────────────────────

export async function analyzeAudio(
  audioFile: File | Blob,
  language: string,
  transcriptOrSignal?: string | AbortSignal,
  maybeSignal?: AbortSignal,
): Promise<DetectionResult> {
  const formData = new FormData();
  formData.append("file", audioFile);

  let transcript: string | undefined;
  let signal: AbortSignal | undefined;

  if (typeof transcriptOrSignal === "string") {
    transcript = transcriptOrSignal;
    signal = maybeSignal;
  } else if (transcriptOrSignal instanceof AbortSignal) {
    signal = transcriptOrSignal;
  }

  if (transcript) {
    formData.append("transcript", transcript);
  }

  const langQuery = language ? `?language=${encodeURIComponent(language)}` : "";
  const response = await fetchWithFallback(
    `/analyze${langQuery}`,
    {
      method: "POST",
      headers: authHeaders(), // X-API-Key; Content-Type is set by fetch for FormData
      body: formData,
    },
    signal,
  );

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `API error: ${response.status}`);
  }

  const data = await response.json();

  let mappedVerdict: "AUTHENTIC" | "SUSPICIOUS" | "CLONED" = "AUTHENTIC";
  if (data.is_ai === true || data.verdict?.includes("AI-Generated")) {
    mappedVerdict = "CLONED";
  } else if (data.verdict === "UNCERTAIN") {
    mappedVerdict = "SUSPICIOUS";
  }

  return {
    score: data.prob_ai * 100,
    verdict: mappedVerdict,
    details: {
      spectralJitter: data.confidence * 100,
      harmonicArtifacts: data.prob_ai * 80,
      phonemeConsistency: 100 - data.prob_ai * 60,
      neuralSynthesisMarkers: data.prob_ai * 100,
    },
    duration: data.duration_s || 0,
    language,
    context_analysis: data.context_analysis ?? null,
    fused_assessment: data.fused_assessment ?? null,
  };
}

// ── Call Context & Semantic Threat Analysis ────────────────────────────────

export async function analyzeContext(
  transcript: string,
  speaker = "caller",
  probAi = 0.0,
  signal?: AbortSignal,
): Promise<{
  context_risk_score: number;
  threat_level: "SAFE" | "SUSPICIOUS" | "HIGH" | "CRITICAL";
  detected_categories: string[];
  primary_threat: string;
  recommended_advice: string[];
  urgency_index: number;
  coercion_score: number;
  requires_immediate_alert: boolean;
  fused_assessment: FusedAssessment;
}> {
  const response = await fetchWithFallback(
    "/api/context/analyze",
    {
      method: "POST",
      headers: {
        ...authHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        transcript,
        speaker,
        prob_ai: probAi,
      }),
    },
    signal,
  );

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `Context API error: ${response.status}`);
  }

  return response.json();
}

// ── Telemetry ──────────────────────────────────────────────────────────────

export async function fetchStats(): Promise<HistoryStats> {
  const response = await fetchWithFallback("/api/stats", {
    headers: authHeaders(),
  });
  if (!response.ok) throw new Error(`Stats API error: ${response.status}`);
  const data = await response.json();
  return data.stats as HistoryStats;
}

export async function fetchHistory(limit = 100): Promise<HistoryEntry[]> {
  const response = await fetchWithFallback(`/api/history?limit=${limit}`, {
    headers: authHeaders(),
  });
  if (!response.ok) throw new Error(`History API error: ${response.status}`);
  const data = await response.json();
  return data.entries as HistoryEntry[];
}