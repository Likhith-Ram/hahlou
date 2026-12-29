/**
 * context/AppContext.tsx — Local settings, theme mode, account profile,
 * trusted contacts, custom backend URL, and post-call reports.
 *
 * Persisted via AsyncStorage. No external analytics or hidden cloud sync.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { useColorScheme } from 'react-native';

import { palette, type AppPalette } from '@/constants/Colors';
import { setApiBaseUrlOverride, type InterventionTier } from '@/services/api';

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

interface PersistedState {
  themeMode: ThemeMode;
  hasSeenOnboarding: boolean;
  user: LocalUser | null;
  trustedPhones: string[];
  callSessions: LocalCallSession[];
  backendUrlOverride: string | null;
}

const STORAGE_KEY = 'hahlou.appState.v1';

const DEFAULT_STATE: PersistedState = {
  themeMode: 'system',
  hasSeenOnboarding: false,
  user: null,
  trustedPhones: [],
  callSessions: [],
  backendUrlOverride: null,
};

export function normalizePhone(raw: string): string {
  return raw
    .replace(/[^\d+]/g, '')
    .replace(/^\+?91(?=\d{10}$)/, '')
    .replace(/^0(?=\d{10}$)/, '');
}

interface AppContextValue extends PersistedState {
  hydrated: boolean;
  resolvedTheme: 'light' | 'dark';
  colors: AppPalette;
  setThemeMode: (mode: ThemeMode) => void;
  completeOnboarding: () => void;
  resetOnboarding: () => void;
  signInLocal: (name: string, identifier: string) => void;
  signOutLocal: () => void;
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
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    let active = true;
    AsyncStorage.getItem(STORAGE_KEY)
      .then((raw) => {
        if (!active) return;
        if (raw) {
          const parsed = JSON.parse(raw) as Partial<PersistedState>;
          const merged: PersistedState = {
            themeMode: parsed.themeMode ?? 'system',
            hasSeenOnboarding: Boolean(parsed.hasSeenOnboarding),
            user: parsed.user ?? null,
            trustedPhones: Array.isArray(parsed.trustedPhones) ? parsed.trustedPhones : [],
            callSessions: Array.isArray(parsed.callSessions) ? parsed.callSessions : [],
            backendUrlOverride: parsed.backendUrlOverride ?? null,
          };
          setApiBaseUrlOverride(merged.backendUrlOverride);
          setState(merged);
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
  }, []);

  const persist = useCallback((updater: (prev: PersistedState) => PersistedState) => {
    setState((prev) => {
      const next = updater(prev);
      AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(next)).catch(() => {
        // Non-fatal storage write failure
      });
      return next;
    });
  }, []);

  const setThemeMode = useCallback(
    (themeMode: ThemeMode) => persist((prev) => ({ ...prev, themeMode })),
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

  const toggleTrustedPhone = useCallback(
    (phone: string) => {
      const norm = normalizePhone(phone);
      if (!norm) return;
      persist((prev) => {
        const exists = prev.trustedPhones.includes(norm);
        return {
          ...prev,
          trustedPhones: exists
            ? prev.trustedPhones.filter((p) => p !== norm)
            : [...prev.trustedPhones, norm],
        };
      });
    },
    [persist],
  );

  const isTrustedPhone = useCallback(
    (phone: string) => {
      const norm = normalizePhone(phone);
      return Boolean(norm) && state.trustedPhones.includes(norm);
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

  const value = useMemo<AppContextValue>(
    () => ({
      ...state,
      hydrated,
      resolvedTheme,
      colors: resolvedTheme === 'light' ? palette.light : palette.dark,
      setThemeMode,
      completeOnboarding,
      resetOnboarding,
      signInLocal,
      signOutLocal,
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
      setThemeMode,
      completeOnboarding,
      resetOnboarding,
      signInLocal,
      signOutLocal,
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
