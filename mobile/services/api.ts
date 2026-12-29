/**
 * services/api.ts — Hahlou API client.
 *
 * All communication with the FastAPI backend goes through this module.
 * Set EXPO_PUBLIC_API_URL and EXPO_PUBLIC_API_KEY in mobile/.env for physical
 * devices or deployed environments.
 */

import { Platform } from 'react-native';

declare const process: { env: Record<string, string | undefined> };

const getDefaultBaseUrl = (): string => {
  const configured = process.env.EXPO_PUBLIC_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, '');
  }
  if (Platform.OS === 'android') return 'http://10.0.2.2:8000';
  return 'http://localhost:8000';
};

export const DEFAULT_API_BASE_URL: string = getDefaultBaseUrl();
let runtimeBaseUrlOverride: string | null = null;

export function setApiBaseUrlOverride(url: string | null): void {
  runtimeBaseUrlOverride = url?.trim().replace(/\/+$/, '') || null;
}

export function getApiBaseUrl(): string {
  return runtimeBaseUrlOverride || DEFAULT_API_BASE_URL;
}

export const API_BASE_URL: string = DEFAULT_API_BASE_URL;

// Never silently bake a dev secret into production builds.
export const API_KEY: string =
  process.env.EXPO_PUBLIC_API_KEY?.trim() || (__DEV__ ? 'dev-key-change-me' : '');

// ── Types ────────────────────────────────────────────────────────────────

export type InterventionTier = 'MONITOR' | 'CHALLENGE' | 'INTERVENE';

export interface ContextAnalysis {
  context_risk_score: number;
  threat_level: 'SAFE' | 'SUSPICIOUS' | 'HIGH' | 'CRITICAL';
  detected_categories: string[];
  primary_threat: string;
  recommended_advice: string[];
  urgency_index: number;
  coercion_score: number;
  requires_immediate_alert: boolean;
}

export interface FusedAssessment {
  overall_risk_score: number;
  overall_risk_pct: number;
  verdict: string;
  risk_level: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW';
  alert_title: string;
  alert_message: string;
  recommended_action: 'TERMINATE_CALL' | 'CHALLENGE_WITH_OTP' | 'WARN_USER' | 'ALLOW';
  intervention_tier: InterventionTier;
  evidence_chips: string[];
  threat_reasons: string[];
  user_guidance: string[];
  should_alert_user: boolean;
  is_cloned_voice: boolean;
  is_social_engineering: boolean;
}

export interface DetectionResult {
  filename: string;
  verdict: string;
  probability: number;
  confidence_pct: number;
  risk_band: string;
  risk_level: 'high' | 'suspicious' | 'uncertain' | 'low';
  duration_s: number;
  is_ai: boolean;
  model_loaded: boolean;
  regime?: string;
  context_analysis?: ContextAnalysis | null;
  fused_assessment?: FusedAssessment | null;
}

export interface HistoryEntry {
  id: string;
  timestamp: string | null;
  filename: string;
  verdict: string;
  confidence_pct: number;
  risk_band: string;
  probability: number;
}

export interface HistoryResponse {
  total: number;
  entries: HistoryEntry[];
}

export interface HistoryStats {
  total: number;
  ai_detected: number;
  human_detected: number;
  uncertain: number;
  ai_detection_rate: number;
  avg_confidence: number;
}

export interface HealthResponse {
  status: 'healthy' | 'degraded';
  model_loaded: boolean;
  model_error: string | null;
  version: string;
  uptime_s: number;
}

// ── Error helper ─────────────────────────────────────────────────────────

export class ApiError extends Error {
  constructor(
    public statusCode: number,
    public detail: string,
  ) {
    super(detail);
    this.name = 'ApiError';
  }
}

async function fetchWithTimeout(
  url: string,
  options: RequestInit = {},
  timeoutMs: number = 15_000,
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } catch (err: any) {
    const base = getApiBaseUrl();
    if (err?.name === 'AbortError') {
      throw new ApiError(408, `Request timed out reaching ${base}.`);
    }
    const detail = err?.message ? ` (${err.message})` : '';
    throw new ApiError(0, `Cannot reach backend at ${base}${detail}.`);
  } finally {
    clearTimeout(timer);
  }
}

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) };
  if (API_KEY) {
    headers['X-API-Key'] = API_KEY;
  }
  return headers;
}

async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      // Non-JSON response body
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

// ── Mapping helpers ──────────────────────────────────────────────────────

export function mapRiskLevel(riskBand: string, isAi: boolean): DetectionResult['risk_level'] {
  const upper = riskBand.toUpperCase();
  if (upper.startsWith('HIGH RISK')) return 'high';
  if (upper.startsWith('SUSPICIOUS')) return 'suspicious';
  if (upper.startsWith('UNCERTAIN')) return 'uncertain';
  if (upper.startsWith('LOW RISK')) return 'low';
  return isAi ? 'high' : 'low';
}

export function mapEntryToTier(entry: HistoryEntry): InterventionTier {
  const v = entry.verdict.toLowerCase();
  if (v === 'synthetic_clone' || entry.confidence_pct >= 80) return 'INTERVENE';
  if (v === 'suspicious' || entry.confidence_pct >= 40) return 'CHALLENGE';
  return 'MONITOR';
}

export function tierLabel(tier: InterventionTier): string {
  if (tier === 'INTERVENE') return 'Intervene';
  if (tier === 'CHALLENGE') return 'Challenge';
  return 'Monitor';
}

// ── Endpoints ────────────────────────────────────────────────────────────

export async function detectAudio(
  fileUri: string,
  filename: string,
  mimeType: string = 'audio/wav',
  transcript?: string,
  persist: boolean = true,
): Promise<DetectionResult> {
  const formData = new FormData();
  formData.append('file', {
    uri: fileUri,
    name: filename,
    type: mimeType,
  } as any);

  const trimmed = transcript?.trim();
  if (trimmed) {
    formData.append('transcript', trimmed);
  }
  if (!persist) {
    formData.append('persist', 'false');
  }

  const response = await fetchWithTimeout(`${getApiBaseUrl()}/analyze`, {
    method: 'POST',
    headers: authHeaders(),
    body: formData,
  }, 30_000);

  const raw = await handleResponse<{
    verdict: string;
    risk_band: string;
    risk_css: string;
    prob_ai: number;
    confidence: number;
    confidence_pct: number;
    duration_s: number;
    is_ai: boolean;
    model_loaded: boolean;
    regime?: string;
    context_analysis?: ContextAnalysis | null;
    fused_assessment?: FusedAssessment | null;
  }>(response);

  return {
    filename,
    verdict: raw.verdict,
    probability: raw.prob_ai,
    confidence_pct: raw.confidence_pct,
    risk_band: raw.risk_band,
    risk_level: mapRiskLevel(raw.risk_band, raw.is_ai),
    duration_s: raw.duration_s,
    is_ai: raw.is_ai,
    model_loaded: raw.model_loaded,
    regime: raw.regime,
    context_analysis: raw.context_analysis ?? null,
    fused_assessment: raw.fused_assessment ?? null,
  };
}

export async function analyzeContext(
  transcript: string,
  speaker: string = 'caller',
  probAi: number = 0.0,
): Promise<{
  context_risk_score: number;
  threat_level: ContextAnalysis['threat_level'];
  detected_categories: string[];
  primary_threat: string;
  recommended_advice: string[];
  urgency_index: number;
  coercion_score: number;
  requires_immediate_alert: boolean;
  fused_assessment: FusedAssessment;
}> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/context/analyze`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ transcript, speaker, prob_ai: probAi }),
  });
  return handleResponse(response);
}

export async function sendCallerOtp(callerPhone: string): Promise<{ status: string }> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/otp/send`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ caller_phone: callerPhone }),
  });
  return handleResponse(response);
}

export async function getHistory(
  limit: number = 50,
  offset: number = 0,
): Promise<HistoryResponse> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/history?${params}`, {
    headers: authHeaders(),
  });
  return handleResponse<HistoryResponse>(response);
}

export async function getStats(): Promise<{ stats: HistoryStats }> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/stats`, {
    headers: authHeaders(),
  });
  return handleResponse<{ stats: HistoryStats }>(response);
}

export async function clearHistory(): Promise<{ message: string }> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/history`, {
    method: 'DELETE',
    headers: authHeaders(),
  });
  return handleResponse<{ message: string }>(response);
}

export async function checkHealth(): Promise<HealthResponse> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/health`, {}, 8_000);
  return handleResponse<HealthResponse>(response);
}
