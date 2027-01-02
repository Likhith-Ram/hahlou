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

export interface AuthTokens {
  accessToken: string;
  refreshToken: string;
  userId?: string | null;
  deviceId?: string | null;
  expiresAt?: number;
}

export type AuthTokensRefreshedCallback = (tokens: AuthTokens | null) => void;

export interface AnalysisContextOptions {
  callerPhone?: string;
  callerIsTrusted?: boolean;
  sessionId?: string;
  language?: string;
}

export type OtpPurposeV2 = 'login' | 'caller_challenge' | 'trusted_circle_verify';

export interface OtpRequestResponseV2 {
  challenge_id: string;
  purpose: OtpPurposeV2;
  delivery_status: string;
  expires_in_s: number;
  resend_after_s: number;
}

export interface OtpVerifyParamsV2 {
  challengeId?: string;
  phoneE164: string;
  code: string;
  purpose?: OtpPurposeV2;
  platform?: string;
  deviceFingerprint?: string;
  attestationKeyId?: string;
  pushToken?: string;
}

export interface CallerChallengeVerifyParamsV2 {
  challengeId?: string;
  phoneE164: string;
  code: string;
}

export interface CallerChallengeVerifyResponseV2 {
  status: string;
  verified?: boolean;
  challenge_id?: string;
  session_id?: string | null;
  purpose?: OtpPurposeV2;
}

export interface TokenPairResponseV2 {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in_s: number;
  refresh_expires_in_s?: number | null;
  user_id?: string | null;
  device_id?: string | null;
  is_new_user: boolean;
}

export interface WsTicketResponseV2 {
  ticket: string;
  expires_in_s: number;
}

export interface TrustedContactCreate {
  contact_name: string;
  contact_phone: string;
  relationship_type?: string | null;
}

export interface TrustedContactRead extends TrustedContactCreate {
  id: string;
  user_id: string;
}

export interface DeviceReadV2 {
  id: string;
  user_id: string;
  platform: string;
  device_fingerprint: string;
  attestation_key_id?: string | null;
  push_token?: string | null;
  created_at?: string | null;
  last_seen_at?: string | null;
  revoked_at?: string | null;
}

export interface MeProfileResponse {
  id: string;
  phone_number: string;
  full_name?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  contacts: TrustedContactRead[];
  devices: DeviceReadV2[];
}

export interface ScanHistoryItemV2 {
  id: string;
  user_id?: string | null;
  session_id?: string | null;
  language?: string | null;
  impersonation_risk_score: number;
  verdict: string;
  audio_sha256?: string | null;
  spectral_features?: Record<string, unknown> | null;
  scanned_at?: string | null;
}

export interface ScanHistoryResponseV2 {
  items: ScanHistoryItemV2[];
  next_cursor?: string | null;
}

export interface ReputationLookupResponseV2 {
  caller_phone_e164: string;
  is_trusted_contact: boolean;
  prior_synthetic_clone_count: number;
  prior_call_blocked_count: number;
  risk_tier: string;
}

export type SessionActionEnumV2 =
  | 'challenge_otp'
  | 'alert_trusted_circle'
  | 'block_call'
  | 'mark_cleared'
  | 'terminate';

export interface SessionActionRequestV2 {
  action: SessionActionEnumV2;
  reason?: string | null;
  target_phone?: string | null;
  metadata?: Record<string, unknown> | null;
}

export interface AuditEventReadV2 {
  id: string;
  scan_id?: string | null;
  user_id?: string | null;
  session_id?: string | null;
  action_triggered: string;
  payload?: Record<string, unknown> | null;
  created_at?: string | null;
}

export interface TelephonySessionReadV2 {
  id: string;
  user_id?: string | null;
  caller_phone?: string | null;
  claimed_identity?: string | null;
  carrier_call_id?: string | null;
  stir_shaken_attestation?: string | null;
  forwarding_diversion?: string | null;
  metadata_json?: Record<string, unknown> | null;
  session_status: string;
  started_at?: string | null;
  ended_at?: string | null;
}

export interface TelephonySessionDetailResponseV2 extends TelephonySessionReadV2 {
  scans: ScanHistoryItemV2[];
  audit_events: AuditEventReadV2[];
}

export interface SessionActionResponseV2 {
  session_id?: string;
  session_status?: string;
  action?: SessionActionEnumV2 | string;
  action_triggered?: string;
  audit_event?: AuditEventReadV2 | null;
  challenge?: OtpRequestResponseV2 | null;
  scans?: ScanHistoryItemV2[];
  audit_events?: AuditEventReadV2[];
  [key: string]: unknown;
}

// ── v2 Session State ─────────────────────────────────────────────────────

let currentAuthTokens: AuthTokens | null = null;
let authSessionGeneration = 0;
let refreshInFlightPromise: Promise<AuthTokens> | null = null;
const authRefreshListeners = new Set<AuthTokensRefreshedCallback>();

export function setAuthTokens(tokens: AuthTokens | null): void {
  authSessionGeneration += 1;
  currentAuthTokens = tokens;
}

export function getAuthTokens(): AuthTokens | null {
  return currentAuthTokens;
}

export function onAuthTokensRefreshed(
  cb: AuthTokensRefreshedCallback | null,
): () => void {
  if (!cb) {
    authRefreshListeners.clear();
    return () => {};
  }
  authRefreshListeners.add(cb);
  return () => {
    authRefreshListeners.delete(cb);
  };
}

function notifyAuthTokensRefreshed(tokens: AuthTokens | null): void {
  authRefreshListeners.forEach((listener) => {
    try {
      listener(tokens);
    } catch {
      // Listener errors should not break token refresh propagation.
    }
  });
}

function tokenPairToAuthTokens(
  res: TokenPairResponseV2,
  fallback?: AuthTokens | null,
): AuthTokens {
  return {
    accessToken: res.access_token,
    refreshToken: res.refresh_token,
    userId: res.user_id ?? fallback?.userId ?? null,
    deviceId: res.device_id ?? fallback?.deviceId ?? null,
    expiresAt:
      typeof res.expires_in_s === 'number'
        ? Date.now() + res.expires_in_s * 1000
        : undefined,
  };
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

function toHeaderRecord(headers?: RequestInit['headers']): Record<string, string> {
  if (!headers) return {};
  if (typeof Headers !== 'undefined' && headers instanceof Headers) {
    const record: Record<string, string> = {};
    headers.forEach((value, key) => {
      record[key] = value;
    });
    return record;
  }
  if (Array.isArray(headers)) {
    const record: Record<string, string> = {};
    for (const [key, value] of headers) {
      record[key] = value;
    }
    return record;
  }
  return { ...(headers as Record<string, string>) };
}

function authHeaders(
  extra?: Record<string, string>,
  options?: { includeBearer?: boolean; bearerToken?: string | null },
): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) };
  const includeBearer = options?.includeBearer ?? true;
  if (includeBearer) {
    const token = options?.bearerToken ?? currentAuthTokens?.accessToken;
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
  }
  if (API_KEY) {
    headers['X-API-Key'] = API_KEY;
  }
  return headers;
}

async function performSingleFlightRefresh(refreshToken: string): Promise<AuthTokens> {
  if (refreshInFlightPromise) {
    return refreshInFlightPromise;
  }
  const previousSnapshot = currentAuthTokens;
  const promise = (async () => {
    const pair = await refreshTokensV2(refreshToken);
    return currentAuthTokens ?? tokenPairToAuthTokens(pair, previousSnapshot);
  })();
  refreshInFlightPromise = promise;
  try {
    return await promise;
  } finally {
    if (refreshInFlightPromise === promise) {
      refreshInFlightPromise = null;
    }
  }
}

export async function fetchWithAuthRetry(
  url: string,
  initOrFactory: RequestInit | (() => RequestInit) = {},
  timeoutMs: number = 15_000,
): Promise<Response> {
  const buildRequestInit = (overrideBearer?: string): RequestInit => {
    const baseInit =
      typeof initOrFactory === 'function' ? initOrFactory() : initOrFactory;
    const baseHeaders = toHeaderRecord(baseInit.headers);
    if (overrideBearer !== undefined) {
      delete baseHeaders['authorization'];
      delete baseHeaders['Authorization'];
    }
    return {
      ...baseInit,
      headers: authHeaders(baseHeaders, { bearerToken: overrideBearer }),
    };
  };

  const tokenBefore = currentAuthTokens?.accessToken ?? null;
  const firstResponse = await fetchWithTimeout(url, buildRequestInit(), timeoutMs);
  if (firstResponse.status !== 401) {
    return firstResponse;
  }

  const currentTokenNow = currentAuthTokens?.accessToken ?? null;
  let refreshedTokens: AuthTokens | null = null;

  if (currentTokenNow && currentTokenNow !== tokenBefore) {
    // Another concurrent call already refreshed the token pair.
    refreshedTokens = currentAuthTokens;
  } else if (refreshInFlightPromise) {
    refreshedTokens = await refreshInFlightPromise;
  } else if (currentAuthTokens?.refreshToken) {
    refreshedTokens = await performSingleFlightRefresh(currentAuthTokens.refreshToken);
  } else {
    return firstResponse;
  }

  if (!refreshedTokens?.accessToken) {
    return firstResponse;
  }

  return fetchWithTimeout(
    url,
    buildRequestInit(refreshedTokens.accessToken),
    timeoutMs,
  );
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
  if (response.status === 204 || response.status === 205) {
    return undefined as T;
  }
  if (typeof response.text === 'function') {
    const text = await response.text();
    if (!text.trim()) {
      return undefined as T;
    }
    return JSON.parse(text) as T;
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

function appendAnalysisContextFields(
  target: Record<string, unknown>,
  options?: AnalysisContextOptions,
): void {
  const callerPhone = options?.callerPhone?.trim();
  if (callerPhone) {
    target.caller_phone = callerPhone;
  }
  if (typeof options?.callerIsTrusted === 'boolean') {
    target.caller_is_trusted = options.callerIsTrusted;
  }
  const sessionId = options?.sessionId?.trim();
  if (sessionId) {
    target.session_id = sessionId;
  }
}

export async function detectAudio(
  fileUri: string,
  filename: string,
  mimeType: string = 'audio/wav',
  transcript?: string,
  persist: boolean = true,
  options?: AnalysisContextOptions,
): Promise<DetectionResult> {
  const buildInit = (): RequestInit => {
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
    const callerPhone = options?.callerPhone?.trim();
    if (callerPhone) {
      formData.append('caller_phone', callerPhone);
    }
    if (typeof options?.callerIsTrusted === 'boolean') {
      formData.append('caller_is_trusted', options.callerIsTrusted ? 'true' : 'false');
    }
    const sessionId = options?.sessionId?.trim();
    if (sessionId) {
      formData.append('session_id', sessionId);
    }

    return {
      method: 'POST',
      body: formData,
    };
  };

  const lang = options?.language?.trim();
  const query = lang ? `?language=${encodeURIComponent(lang)}` : '';
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/analyze${query}`,
    buildInit,
    30_000,
  );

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
  options?: AnalysisContextOptions,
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
  const payload: Record<string, unknown> = {
    transcript,
    speaker,
    prob_ai: probAi,
  };
  appendAnalysisContextFields(payload, options);

  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/api/context/analyze`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
  return handleResponse(response);
}

export async function sendCallerOtp(callerPhone: string): Promise<{ status: string }> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/api/otp/send`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ caller_phone: callerPhone }),
    }),
  );
  return handleResponse(response);
}

export async function getHistory(
  limit: number = 50,
  offset: number = 0,
): Promise<HistoryResponse> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/api/history?${params}`);
  return handleResponse<HistoryResponse>(response);
}

export async function getStats(): Promise<{ stats: HistoryStats }> {
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/api/stats`);
  return handleResponse<{ stats: HistoryStats }>(response);
}

export async function clearHistory(): Promise<{ message: string }> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/api/history`,
    () => ({ method: 'DELETE' }),
  );
  return handleResponse<{ message: string }>(response);
}

export async function checkHealth(): Promise<HealthResponse> {
  const response = await fetchWithTimeout(`${getApiBaseUrl()}/api/health`, {}, 8_000);
  return handleResponse<HealthResponse>(response);
}

// ── v2 Auth, Profile, Scans & Telecom Endpoints ──────────────────────────

export async function requestOtpV2(
  phoneE164: string,
  purpose: OtpPurposeV2 = 'login',
  sessionId?: string,
): Promise<OtpRequestResponseV2> {
  const body: Record<string, unknown> = {
    phone_e164: phoneE164,
    purpose,
  };
  if (sessionId) {
    body.session_id = sessionId;
  }
  const url = `${getApiBaseUrl()}/v2/auth/otp/request`;
  const response =
    purpose === 'login'
      ? await fetchWithTimeout(url, {
          method: 'POST',
          headers: authHeaders(
            { 'Content-Type': 'application/json' },
            { includeBearer: false },
          ),
          body: JSON.stringify(body),
        })
      : await fetchWithAuthRetry(url, () => ({
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }));
  return handleResponse<OtpRequestResponseV2>(response);
}

export async function verifyOtpV2(
  params: OtpVerifyParamsV2,
): Promise<TokenPairResponseV2> {
  const body: Record<string, unknown> = {
    phone_e164: params.phoneE164,
    code: params.code,
    purpose: params.purpose ?? 'login',
  };
  if (params.challengeId) body.challenge_id = params.challengeId;
  if (params.platform !== undefined) {
    body.platform = params.platform;
  } else if (Platform?.OS) {
    body.platform = Platform.OS;
  }
  if (params.deviceFingerprint) body.device_fingerprint = params.deviceFingerprint;
  if (params.attestationKeyId) body.attestation_key_id = params.attestationKeyId;
  if (params.pushToken) body.push_token = params.pushToken;

  const response = await fetchWithTimeout(`${getApiBaseUrl()}/v2/auth/otp/verify`, {
    method: 'POST',
    headers: authHeaders(
      { 'Content-Type': 'application/json' },
      { includeBearer: false },
    ),
    body: JSON.stringify(body),
  });
  const data = await handleResponse<TokenPairResponseV2>(response);
  setAuthTokens(tokenPairToAuthTokens(data));
  return data;
}

export async function verifyCallerChallengeOtpV2(
  params: CallerChallengeVerifyParamsV2,
): Promise<CallerChallengeVerifyResponseV2> {
  const body: Record<string, unknown> = {
    phone_e164: params.phoneE164,
    code: params.code,
    purpose: 'caller_challenge',
  };
  if (params.challengeId) body.challenge_id = params.challengeId;

  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/auth/otp/challenge/verify`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );
  return handleResponse<CallerChallengeVerifyResponseV2>(response);
}

export async function refreshTokensV2(
  refreshToken: string,
  deviceFingerprint?: string,
): Promise<TokenPairResponseV2> {
  const startGen = authSessionGeneration;
  const previousSnapshot = currentAuthTokens;
  const body: Record<string, unknown> = {
    refresh_token: refreshToken,
  };
  if (deviceFingerprint) {
    body.device_fingerprint = deviceFingerprint;
  }

  try {
    const response = await fetchWithTimeout(`${getApiBaseUrl()}/v2/auth/refresh`, {
      method: 'POST',
      headers: authHeaders(
        { 'Content-Type': 'application/json' },
        { includeBearer: false },
      ),
      body: JSON.stringify(body),
    });
    const data = await handleResponse<TokenPairResponseV2>(response);
    if (authSessionGeneration === startGen) {
      const nextTokens = tokenPairToAuthTokens(data, previousSnapshot);
      setAuthTokens(nextTokens);
      notifyAuthTokensRefreshed(nextTokens);
    }
    return data;
  } catch (err) {
    if (
      err instanceof ApiError &&
      (err.statusCode === 401 || err.statusCode === 403) &&
      currentAuthTokens?.refreshToken === refreshToken
    ) {
      setAuthTokens(null);
      notifyAuthTokensRefreshed(null);
    }
    throw err;
  }
}

export async function logoutV2(
  revokeAllDevices: boolean = false,
): Promise<{ message?: string; status?: string }> {
  try {
    const response = await fetchWithAuthRetry(
      `${getApiBaseUrl()}/v2/auth/logout`,
      () => ({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          refresh_token: currentAuthTokens?.refreshToken ?? null,
          revoke_all_devices: revokeAllDevices,
        }),
      }),
    );
    return await handleResponse<{ message?: string; status?: string }>(response);
  } finally {
    setAuthTokens(null);
    notifyAuthTokensRefreshed(null);
  }
}

export async function createStreamTicketV2(): Promise<WsTicketResponseV2> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/auth/stream-ticket`,
    () => ({ method: 'POST' }),
  );
  return handleResponse<WsTicketResponseV2>(response);
}

export async function getMeV2(): Promise<MeProfileResponse> {
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/v2/me`);
  return handleResponse<MeProfileResponse>(response);
}

export async function updateMeV2(
  fullName: string | null,
): Promise<MeProfileResponse> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/me`,
    () => ({
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ full_name: fullName }),
    }),
  );
  return handleResponse<MeProfileResponse>(response);
}

export async function getMyContactsV2(): Promise<TrustedContactRead[]> {
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/v2/me/contacts`);
  return handleResponse<TrustedContactRead[]>(response);
}

export async function addMyContactV2(
  contact: TrustedContactCreate,
): Promise<TrustedContactRead> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/me/contacts`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(contact),
    }),
  );
  return handleResponse<TrustedContactRead>(response);
}

export async function deleteMyContactV2(contactId: string): Promise<void> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/me/contacts/${encodeURIComponent(contactId)}`,
    () => ({ method: 'DELETE' }),
  );
  await handleResponse<void>(response);
}

export async function getMyScansV2(
  limit: number = 20,
  cursor?: string,
): Promise<ScanHistoryResponseV2> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) {
    params.set('cursor', cursor);
  }
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/v2/me/scans?${params}`);
  return handleResponse<ScanHistoryResponseV2>(response);
}

export async function clearMyScansV2(): Promise<{ message?: string; deleted?: number } | void> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/me/scans`,
    () => ({ method: 'DELETE' }),
  );
  return handleResponse<{ message?: string; deleted?: number } | void>(response);
}

export async function getMyStatsV2(): Promise<{ stats: HistoryStats }> {
  const response = await fetchWithAuthRetry(`${getApiBaseUrl()}/v2/me/stats`);
  const raw = await handleResponse<{ stats: HistoryStats } | HistoryStats>(response);
  if (raw && typeof raw === 'object' && 'stats' in raw && raw.stats) {
    return raw;
  }
  return { stats: raw as HistoryStats };
}

export async function lookupReputationV2(
  callerPhoneE164: string,
): Promise<ReputationLookupResponseV2> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/telecom/reputation/lookup`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ caller_phone_e164: callerPhoneE164 }),
    }),
  );
  return handleResponse<ReputationLookupResponseV2>(response);
}

export async function listTelecomSessionsV2(
  limit: number = 50,
  offset: number = 0,
): Promise<TelephonySessionReadV2[]> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/telecom/sessions?${params}`,
  );
  const raw = await handleResponse<
    TelephonySessionReadV2[] | { items?: TelephonySessionReadV2[] }
  >(response);
  if (Array.isArray(raw)) {
    return raw;
  }
  if (raw && Array.isArray(raw.items)) {
    return raw.items;
  }
  return [];
}

export async function getTelecomSessionV2(
  sessionId: string,
): Promise<TelephonySessionDetailResponseV2> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/telecom/sessions/${encodeURIComponent(sessionId)}`,
  );
  return handleResponse<TelephonySessionDetailResponseV2>(response);
}

export async function triggerSessionActionV2(
  sessionId: string,
  actionPayload: SessionActionRequestV2,
): Promise<SessionActionResponseV2> {
  const response = await fetchWithAuthRetry(
    `${getApiBaseUrl()}/v2/telecom/sessions/${encodeURIComponent(sessionId)}/action`,
    () => ({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(actionPayload),
    }),
  );
  return handleResponse<SessionActionResponseV2>(response);
}
