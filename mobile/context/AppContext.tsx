/**
 * context/AppContext.tsx — Local settings, theme mode, account profile,
 * trusted contacts, custom backend URL, and post-call reports.
 *
 * Persisted via AsyncStorage. No external analytics or hidden cloud sync.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useColorScheme } from 'react-native';

import { palette, type AppPalette } from '@/constants/Colors';
import {
  addMyContactV2,
  getAuthTokens,
  getMeV2,
  getMyContactsV2,
  logoutV2,
  onAuthTokensRefreshed,
  setApiBaseUrlOverride,
  setAuthTokens,
  type AuthTokens,
  type InterventionTier,
  type MeProfileResponse,
} from '@/services/api';

export type ThemeMode = 'system' | 'light' | 'dark';

export interface LocalUser {
  name: string;
  identifier: string;
  createdAt: string;
}

export interface LocalCallSession {
  id: string;
  calleeName: string;
  calleeNumber: string;
  startedAt: string;
  durationS: number;
  score: number;
  tier: InterventionTier;
  verdict: string;
  alertTitle: string;
  transcript: string;
  evidenceChips: string[];
  guidance: string[];
  audioUri: string | null;
  chunksAnalyzed: number;
}

export type DetectionLanguage = 'English' | 'Hindi' | 'Tamil' | 'Telugu';

interface PersistedState {
  themeMode: ThemeMode;
  detectionLanguage: DetectionLanguage;
  hasSeenOnboarding: boolean;
  user: LocalUser | null;
  trustedPhones: string[];
  callSessions: LocalCallSession[];
  backendUrlOverride: string | null;
  // NOTE(R4): migrate refresh token storage to expo-secure-store during prebuild
  authTokens: AuthTokens | null;
  v2Profile: MeProfileResponse | null;
}

const STORAGE_KEY = 'hahlou.appState.v1';

const DEFAULT_STATE: PersistedState = {
  themeMode: 'system',
  detectionLanguage: 'English',
  hasSeenOnboarding: false,
  user: null,
  trustedPhones: [],
  callSessions: [],
  backendUrlOverride: null,
  // NOTE(R4): migrate refresh token storage to expo-secure-store during prebuild
  authTokens: null,
  v2Profile: null,
};

const E164_RE = /^\+[1-9]\d{6,14}$/;
const ALLOWED_PHONE_CHARS_RE = /^[+\d\s\-().]+$/;
const IN_MOBILE_10_RE = /^[6-9]\d{9}$/;
const IN_TRUNK_11_RE = /^0[6-9]\d{9}$/;
const IN_CC_12_RE = /^91[6-9]\d{9}$/;
const NANP_10_RE = /^[2-9]\d{2}[2-9]\d{6}$/;
const NANP_11_RE = /^1[2-9]\d{2}[2-9]\d{6}$/;

export function normalizePhone(raw: string): string {
  return raw
    .replace(/[^\d+]/g, '')
    .replace(/^\+?91(?=\d{10}$)/, '')
    .replace(/^0(?=\d{10}$)/, '');
}

export function normalizePhoneE164(
  raw: string,
  defaultCountry: string = 'IN',
): string | null {
  if (typeof raw !== 'string') return null;
  const text = raw.trim();
  if (!text || !ALLOWED_PHONE_CHARS_RE.test(text)) {
    return null;
  }

  const cleaned = text.replace(/[\s\-().]+/g, '');
  if (!cleaned) return null;
  if (cleaned.includes('+') && (!cleaned.startsWith('+') || cleaned.slice(1).includes('+'))) {
    return null;
  }

  let candidate: string | null = null;
  if (cleaned.startsWith('+')) {
    candidate = cleaned;
  } else if (cleaned.startsWith('00')) {
    candidate = `+${cleaned.slice(2)}`;
  } else {
    const country = (defaultCountry || 'IN').trim().toUpperCase();
    if (country === 'IN') {
      if (IN_MOBILE_10_RE.test(cleaned)) {
        candidate = `+91${cleaned}`;
      } else if (IN_TRUNK_11_RE.test(cleaned)) {
        candidate = `+91${cleaned.slice(1)}`;
      } else if (IN_CC_12_RE.test(cleaned)) {
        candidate = `+${cleaned}`;
      }
    } else if (country === 'US' || country === 'CA') {
      if (NANP_10_RE.test(cleaned)) {
        candidate = `+1${cleaned}`;
      } else if (NANP_11_RE.test(cleaned)) {
        candidate = `+${cleaned}`;
      }
    }
  }

  if (!candidate || !E164_RE.test(candidate)) {
    return null;
  }
  return candidate;
}

function setsIntersect(a: Set<string>, b: Set<string>): boolean {
  for (const v of a) {
    if (b.has(v)) return true;
  }
  return false;
}

function phoneComparisonVariants(raw: string): Set<string> {
  const variants = new Set<string>();
  const trimmed = (raw || '').trim();
  if (!trimmed) return variants;

  const localNorm = normalizePhone(trimmed);
  if (localNorm) variants.add(localNorm);

  const e164 = normalizePhoneE164(trimmed);
  if (e164) variants.add(e164);

  let cleaned = trimmed.replace(/[^\d+]/g, '');
  if (cleaned.startsWith('00')) {
    cleaned = `+${cleaned.slice(2)}`;
  }
  if (cleaned.includes('+')) {
    const hasLeadingPlus = cleaned.startsWith('+');
    cleaned = (hasLeadingPlus ? '+' : '') + cleaned.replace(/\+/g, '');
  }
  if (!cleaned) return variants;

  variants.add(cleaned);
  const digits = cleaned.startsWith('+') ? cleaned.slice(1) : cleaned;
  if (!digits) return variants;

  if (cleaned.startsWith('+91') && digits.length === 12) {
    const national = digits.slice(2);
    variants.add(national);
    variants.add(`0${national}`);
    variants.add(digits);
  } else if (!cleaned.startsWith('+')) {
    if (digits.length === 10) {
      variants.add(`+91${digits}`);
      variants.add(`91${digits}`);
    } else if (digits.length === 11 && digits.startsWith('0')) {
      const national = digits.slice(1);
      variants.add(national);
      variants.add(`+91${national}`);
      variants.add(`91${national}`);
    } else if (digits.length === 12 && digits.startsWith('91')) {
      const national = digits.slice(2);
      variants.add(`+${digits}`);
      variants.add(national);
      variants.add(`0${national}`);
    }
  }
  return variants;
}

export interface AppContextValue extends PersistedState {
  hydrated: boolean;
  resolvedTheme: 'light' | 'dark';
  colors: AppPalette;
  isAuthenticatedV2: boolean;
  setThemeMode: (mode: ThemeMode) => void;
  setDetectionLanguage: (lang: DetectionLanguage) => void;
  completeOnboarding: () => void;
  resetOnboarding: () => void;
  signInLocal: (name: string, identifier: string) => void;
  signOutLocal: () => void;
  setV2AuthSession: (tokens: AuthTokens | null, user?: LocalUser | null) => Promise<void>;
  signOutV2: (revokeAllDevices?: boolean) => Promise<void>;
  syncTrustedContactsToBackend: () => Promise<void>;
  toggleTrustedPhone: (phone: string) => void;
  isTrustedPhone: (phone: string) => boolean;
  addCallSession: (session: LocalCallSession) => void;
  clearCallSessions: () => void;
  setBackendUrlOverride: (url: string | null) => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function AppProvider({ children }: { children: React.ReactNode }) {
  const systemScheme = useColorScheme();
  const [state, setState] = useState<PersistedState>(DEFAULT_STATE);
  const stateRef = useRef<PersistedState>(DEFAULT_STATE);
  const [hydrated, setHydrated] = useState(false);

  const persist = useCallback((updater: (prev: PersistedState) => PersistedState) => {
    setState((prev) => {
      const next = updater(prev);
      stateRef.current = next;
      // NOTE(R4): migrate refresh token storage to expo-secure-store during prebuild
      AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(next)).catch(() => {
        // Non-fatal storage write failure
      });
      return next;
    });
  }, []);

  useEffect(() => {
    return onAuthTokensRefreshed((tokens) => {
      persist((prev) => ({
        ...prev,
        authTokens: tokens,
        v2Profile: tokens ? prev.v2Profile : null,
      }));
    });
  }, [persist]);

  useEffect(() => {
    let active = true;
    AsyncStorage.getItem(STORAGE_KEY)
      .then((raw) => {
        if (!active) return;
        if (raw) {
          const parsed = JSON.parse(raw) as Partial<PersistedState>;
          const hydratedTokens =
            parsed.authTokens &&
            typeof parsed.authTokens.accessToken === 'string' &&
            typeof parsed.authTokens.refreshToken === 'string'
              ? parsed.authTokens
              : null;
          const merged: PersistedState = {
            themeMode: parsed.themeMode ?? 'system',
            detectionLanguage: parsed.detectionLanguage ?? 'English',
            hasSeenOnboarding: Boolean(parsed.hasSeenOnboarding),
            user: parsed.user ?? null,
            trustedPhones: Array.isArray(parsed.trustedPhones) ? parsed.trustedPhones : [],
            callSessions: Array.isArray(parsed.callSessions) ? parsed.callSessions : [],
            backendUrlOverride: parsed.backendUrlOverride ?? null,
            authTokens: hydratedTokens,
            v2Profile: hydratedTokens ? (parsed.v2Profile ?? null) : null,
          };
          setApiBaseUrlOverride(merged.backendUrlOverride);
          setAuthTokens(merged.authTokens);
          stateRef.current = merged;
          setState(merged);

          if (merged.authTokens?.accessToken) {
            getMeV2()
              .then((profile) => {
                if (!active || !getAuthTokens()?.accessToken) return;
                persist((prev) => ({
                  ...prev,
                  v2Profile: profile,
                }));
              })
              .catch(() => {
                // Keep hydrated state if backend is offline.
              });
          }
        }
      })
      .catch(() => {
        // Ignore corrupt local state; defaults apply.
      })
      .finally(() => {
        if (active) setHydrated(true);
      });
    return () => {
      active = false;
    };
  }, [persist]);

  const setThemeMode = useCallback(
    (themeMode: ThemeMode) => persist((prev) => ({ ...prev, themeMode })),
    [persist],
  );

  const setDetectionLanguage = useCallback(
    (detectionLanguage: DetectionLanguage) =>
      persist((prev) => ({ ...prev, detectionLanguage })),
    [persist],
  );

  const completeOnboarding = useCallback(
    () => persist((prev) => ({ ...prev, hasSeenOnboarding: true })),
    [persist],
  );

  const resetOnboarding = useCallback(
    () => persist((prev) => ({ ...prev, hasSeenOnboarding: false })),
    [persist],
  );

  const signInLocal = useCallback(
    (name: string, identifier: string) =>
      persist((prev) => ({
        ...prev,
        user: {
          name: name.trim(),
          identifier: identifier.trim(),
          createdAt: new Date().toISOString(),
        },
      })),
    [persist],
  );

  const signOutLocal = useCallback(
    () => persist((prev) => ({ ...prev, user: null })),
    [persist],
  );

  const setV2AuthSession = useCallback(
    async (tokens: AuthTokens | null, user?: LocalUser | null) => {
      setAuthTokens(tokens);
      persist((prev) => ({
        ...prev,
        authTokens: tokens,
        user: user !== undefined ? user : prev.user,
        v2Profile: tokens ? prev.v2Profile : null,
      }));
      if (!tokens?.accessToken) {
        return;
      }
      try {
        const profile = await getMeV2();
        if (!getAuthTokens()?.accessToken) return;
        persist((prev) => ({
          ...prev,
          v2Profile: profile,
          user:
            prev.user ?? {
              name: profile.full_name?.trim() || profile.phone_number,
              identifier: profile.phone_number,
              createdAt: profile.created_at || new Date().toISOString(),
            },
        }));
      } catch {
        // Non-fatal when offline; tokens remain active in state & storage.
      }
    },
    [persist],
  );

  const signOutV2 = useCallback(
    async (revokeAllDevices: boolean = false) => {
      const hasTokens = Boolean(stateRef.current.authTokens || getAuthTokens());
      if (hasTokens) {
        try {
          await logoutV2(revokeAllDevices);
        } catch {
          // Always clear local session even if server logout fails.
        }
      }
      setAuthTokens(null);
      persist((prev) => ({
        ...prev,
        authTokens: null,
        v2Profile: null,
        user: null,
      }));
    },
    [persist],
  );

  const syncTrustedContactsToBackend = useCallback(async () => {
    const activeTokens = stateRef.current.authTokens ?? getAuthTokens();
    if (!activeTokens?.accessToken) {
      return;
    }

    let backendContacts = await getMyContactsV2();
    const backendVariants = new Set<string>();
    for (const contact of backendContacts) {
      for (const v of phoneComparisonVariants(contact.contact_phone)) {
        backendVariants.add(v);
      }
    }

    const localPhones = stateRef.current.trustedPhones;
    let addedAny = false;
    for (const localPhone of localPhones) {
      const localVars = phoneComparisonVariants(localPhone);
      if (!setsIntersect(localVars, backendVariants)) {
        const phoneToPush = normalizePhoneE164(localPhone) ?? localPhone;
        try {
          const created = await addMyContactV2({
            contact_name: 'Trusted contact',
            contact_phone: phoneToPush,
          });
          backendContacts = [...backendContacts, created];
          for (const v of phoneComparisonVariants(created.contact_phone)) {
            backendVariants.add(v);
          }
          addedAny = true;
        } catch {
          // Ignore individual sync error so remaining contacts proceed.
        }
      }
    }

    if (addedAny) {
      try {
        backendContacts = await getMyContactsV2();
      } catch {
        // Keep optimistic merged list if refresh fails.
      }
    }

    persist((prev) => {
      const mergedPhones = [...prev.trustedPhones];
      const existingVariants = new Set<string>();
      for (const p of mergedPhones) {
        for (const v of phoneComparisonVariants(p)) {
          existingVariants.add(v);
        }
      }
      for (const contact of backendContacts) {
        const cVars = phoneComparisonVariants(contact.contact_phone);
        if (!setsIntersect(cVars, existingVariants)) {
          const storedPhone =
            normalizePhone(contact.contact_phone) ||
            normalizePhoneE164(contact.contact_phone) ||
            contact.contact_phone;
          if (storedPhone) {
            mergedPhones.push(storedPhone);
            for (const v of cVars) {
              existingVariants.add(v);
            }
          }
        }
      }

      return {
        ...prev,
        trustedPhones: mergedPhones,
        v2Profile: prev.v2Profile
          ? { ...prev.v2Profile, contacts: backendContacts }
          : prev.v2Profile,
      };
    });
  }, [persist]);

  const toggleTrustedPhone = useCallback(
    (phone: string) => {
      const target = phoneComparisonVariants(phone);
      const norm = normalizePhone(phone) || normalizePhoneE164(phone) || '';
      if (!norm || target.size === 0) return;
      persist((prev) => {
        const exists = prev.trustedPhones.some((stored) =>
          setsIntersect(phoneComparisonVariants(stored), target),
        );
        return {
          ...prev,
          trustedPhones: exists
            ? prev.trustedPhones.filter(
                (stored) => !setsIntersect(phoneComparisonVariants(stored), target),
              )
            : [...prev.trustedPhones, norm],
        };
      });
    },
    [persist],
  );

  const isTrustedPhone = useCallback(
    (phone: string) => {
      const target = phoneComparisonVariants(phone);
      if (target.size === 0) return false;
      return state.trustedPhones.some((stored) =>
        setsIntersect(phoneComparisonVariants(stored), target),
      );
    },
    [state.trustedPhones],
  );

  const addCallSession = useCallback(
    (session: LocalCallSession) =>
      persist((prev) => ({
        ...prev,
        callSessions: [session, ...prev.callSessions].slice(0, 100),
      })),
    [persist],
  );

  const clearCallSessions = useCallback(
    () => persist((prev) => ({ ...prev, callSessions: [] })),
    [persist],
  );

  const setBackendUrlOverride = useCallback(
    (url: string | null) => {
      const cleaned = url?.trim().replace(/\/+$/, '') || null;
      setApiBaseUrlOverride(cleaned);
      persist((prev) => ({ ...prev, backendUrlOverride: cleaned }));
    },
    [persist],
  );

  const resolvedTheme: 'light' | 'dark' =
    state.themeMode === 'system'
      ? systemScheme === 'light'
        ? 'light'
        : 'dark'
      : state.themeMode;

  const isAuthenticatedV2 = Boolean(state.authTokens?.accessToken);

  const value = useMemo<AppContextValue>(
    () => ({
      ...state,
      hydrated,
      resolvedTheme,
      colors: resolvedTheme === 'light' ? palette.light : palette.dark,
      isAuthenticatedV2,
      setThemeMode,
      setDetectionLanguage,
      completeOnboarding,
      resetOnboarding,
      signInLocal,
      signOutLocal,
      setV2AuthSession,
      signOutV2,
      syncTrustedContactsToBackend,
      toggleTrustedPhone,
      isTrustedPhone,
      addCallSession,
      clearCallSessions,
      setBackendUrlOverride,
    }),
    [
      state,
      hydrated,
      resolvedTheme,
      isAuthenticatedV2,
      setThemeMode,
      setDetectionLanguage,
      completeOnboarding,
      resetOnboarding,
      signInLocal,
      signOutLocal,
      setV2AuthSession,
      signOutV2,
      syncTrustedContactsToBackend,
      toggleTrustedPhone,
      isTrustedPhone,
      addCallSession,
      clearCallSessions,
      setBackendUrlOverride,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) {
    throw new Error('useApp must be used inside AppProvider');
  }
  return ctx;
}
