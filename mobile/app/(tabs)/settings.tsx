/**
 * app/(tabs)/settings.tsx — Settings (Pixel Blue · Borderless Tonal).
 *
 * Grouped borderless tonal cards with faint inset dividers, prominent
 * Light / Dark / System segmented pill control, account, languages,
 * trusted contacts, backend status, and replay onboarding.
 */

import * as Contacts from 'expo-contacts';
import { useRouter } from 'expo-router';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import Svg, { Path } from 'react-native-svg';

import {
  normalizePhoneE164,
  useApp,
  type DetectionLanguage,
  type ThemeMode,
} from '@/context/AppContext';
import {
  API_KEY,
  ApiError,
  DEFAULT_API_BASE_URL,
  checkHealth,
  getApiBaseUrl,
  getMeV2,
  getStats,
  requestOtpV2,
  verifyOtpV2,
} from '@/services/api';
import {
  buildCcfMmiCodes,
  dialMmiCode,
  getRoleStatus,
  getTelecomCapabilities,
  requestCallScreeningRole,
  requestDialerRole,
  type CarrierId,
  type TelecomRoleStatus,
} from '@/services/telecomBridge';

function ChevronRight({ color }: { color: string }) {
  return (
    <Svg width={18} height={18} viewBox="0 0 24 24" fill="none">
      <Path
        d="M9 6l6 6-6 6"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

const LANGUAGES: DetectionLanguage[] = ['English', 'Hindi', 'Tamil', 'Telugu'];
const CARRIERS: Array<{ id: CarrierId; label: string }> = [
  { id: 'jio', label: 'Jio' },
  { id: 'airtel', label: 'Airtel' },
  { id: 'vi', label: 'Vi' },
  { id: 'bsnl', label: 'BSNL' },
  { id: 'other', label: 'Other' },
];

export default function SettingsScreen() {
  const router = useRouter();
  const {
    colors,
    themeMode,
    resolvedTheme,
    setThemeMode,
    detectionLanguage,
    setDetectionLanguage,
    user,
    isAuthenticatedV2,
    v2Profile,
    setV2AuthSession,
    signOutLocal,
    signOutV2,
    syncTrustedContactsToBackend,
    resetOnboarding,
    backendUrlOverride,
    setBackendUrlOverride,
    trustedPhones,
    callSessions,
    clearCallSessions,
  } = useApp();

  const isDark = resolvedTheme === 'dark';
  const callGreen = colors.callGreen ?? (isDark ? '#6DD58C' : '#146C2E');

  const [urlInput, setUrlInput] = useState(backendUrlOverride || DEFAULT_API_BASE_URL);
  const [testing, setTesting] = useState(false);
  const [serverMsg, setServerMsg] = useState<string | null>(null);
  const [serverOk, setServerOk] = useState<boolean | null>(null);
  const [contactsNote, setContactsNote] = useState<string | null>(null);
  const [syncingContacts, setSyncingContacts] = useState(false);

  // Inline v2 OTP verification state
  const [otpOpen, setOtpOpen] = useState(false);
  const [otpPhoneInput, setOtpPhoneInput] = useState(user?.identifier ?? '');
  const [otpChallengeId, setOtpChallengeId] = useState<string | null>(null);
  const [otpPhoneE164, setOtpPhoneE164] = useState<string | null>(null);
  const [otpCodeInput, setOtpCodeInput] = useState('');
  const [otpBusy, setOtpBusy] = useState(false);
  const [otpStatus, setOtpStatus] = useState<string | null>(null);

  // R4 native telecom & carrier CCF state
  const capabilities = getTelecomCapabilities();
  const [roleStatus, setRoleStatus] = useState<TelecomRoleStatus | null>(null);
  const [carrier, setCarrier] = useState<CarrierId>('jio');
  const [screeningDid, setScreeningDid] = useState('08071173006');
  const [telecomNote, setTelecomNote] = useState<string | null>(null);

  useEffect(() => {
    setUrlInput(backendUrlOverride || DEFAULT_API_BASE_URL);
  }, [backendUrlOverride]);

  useEffect(() => {
    getRoleStatus()
      .then(setRoleStatus)
      .catch(() => {});
  }, []);

  const handleSaveAndTest = async () => {
    const cleaned = urlInput.trim().replace(/\/+$/, '');
    if (!cleaned || (!cleaned.startsWith('http://') && !cleaned.startsWith('https://'))) {
      setServerOk(false);
      setServerMsg('Enter a URL starting with http:// or https://');
      return;
    }
    setBackendUrlOverride(cleaned === DEFAULT_API_BASE_URL ? null : cleaned);
    setTesting(true);
    setServerMsg(null);
    setServerOk(null);
    try {
      const h = await checkHealth();
      if (isAuthenticatedV2) {
        try {
          const profile = await getMeV2();
          setServerOk(true);
          setServerMsg(
            h.model_loaded
              ? `Connected · Authenticated (${profile.phone_number})`
              : `Connected · Authenticated (${h.status})`,
          );
          return;
        } catch (authErr: any) {
          if (authErr instanceof ApiError && (authErr.statusCode === 401 || authErr.statusCode === 403)) {
            setServerOk(false);
            setServerMsg('Server reachable, but session expired — sign in again with OTP.');
            return;
          }
        }
      }
      if (API_KEY) {
        try {
          await getStats();
          setServerOk(true);
          setServerMsg(
            h.model_loaded
              ? 'Connected · API key valid & model ready'
              : `Connected · API key valid (${h.status})`,
          );
          return;
        } catch (keyErr: any) {
          if (keyErr instanceof ApiError && (keyErr.statusCode === 401 || keyErr.statusCode === 403)) {
            setServerOk(false);
            setServerMsg(`Server reachable, but X-API-Key was rejected (HTTP ${keyErr.statusCode}).`);
            return;
          }
        }
      }
      setServerOk(true);
      setServerMsg(
        h.model_loaded
          ? 'Server reachable · Sign in with OTP for personal sync'
          : `Server reachable · ${h.status}`,
      );
    } catch (err: any) {
      setServerOk(false);
      setServerMsg(
        err instanceof ApiError
          ? err.detail
          : `Could not reach ${getApiBaseUrl()}`,
      );
    } finally {
      setTesting(false);
    }
  };

  const handleRequestInlineOtp = async () => {
    const phoneE164 = normalizePhoneE164(otpPhoneInput.trim());
    if (!phoneE164) {
      setOtpStatus('Enter a valid phone number (e.g., +91 98765 43210).');
      return;
    }
    setOtpBusy(true);
    setOtpStatus(null);
    try {
      const res = await requestOtpV2(phoneE164, 'login');
      setOtpChallengeId(res.challenge_id);
      setOtpPhoneE164(phoneE164);
      setOtpCodeInput('');
      setOtpStatus(`OTP sent to ${phoneE164} (${res.delivery_status}).`);
    } catch (err: any) {
      setOtpStatus(err instanceof ApiError ? err.detail : err?.message || 'OTP request failed.');
    } finally {
      setOtpBusy(false);
    }
  };

  const handleVerifyInlineOtp = async () => {
    if (!otpPhoneE164 || otpCodeInput.trim().length < 4) {
      setOtpStatus('Enter the verification code first.');
      return;
    }
    setOtpBusy(true);
    setOtpStatus(null);
    try {
      const tokenRes = await verifyOtpV2({
        challengeId: otpChallengeId ?? undefined,
        phoneE164: otpPhoneE164,
        code: otpCodeInput.trim(),
        platform: Platform.OS,
        deviceFingerprint: `hahlou-${Platform.OS}-primary`,
      });
      await setV2AuthSession(
        {
          accessToken: tokenRes.access_token,
          refreshToken: tokenRes.refresh_token,
          userId: tokenRes.user_id,
          deviceId: tokenRes.device_id,
          expiresAt: Date.now() + tokenRes.expires_in_s * 1000,
        },
        {
          name: user?.name || otpPhoneE164,
          identifier: otpPhoneE164,
          createdAt: new Date().toISOString(),
        },
      );
      await syncTrustedContactsToBackend().catch(() => {});
      setOtpOpen(false);
      setOtpChallengeId(null);
      setOtpPhoneE164(null);
      setOtpCodeInput('');
      setOtpStatus(null);
    } catch (err: any) {
      setOtpStatus(err instanceof ApiError ? err.detail : err?.message || 'Verification failed.');
    } finally {
      setOtpBusy(false);
    }
  };

  const handleSyncContacts = async () => {
    setSyncingContacts(true);
    setContactsNote(null);
    try {
      await syncTrustedContactsToBackend();
      setContactsNote('Trusted contacts synced with your Hahlou account.');
    } catch (err: any) {
      setContactsNote(err instanceof ApiError ? err.detail : 'Could not sync contacts right now.');
    } finally {
      setSyncingContacts(false);
    }
  };

  const handleEnableScreeningRole = async () => {
    const granted = await requestCallScreeningRole();
    const latest = await getRoleStatus();
    setRoleStatus(latest);
    setTelecomNote(
      granted
        ? 'Call Screening role enabled.'
        : capabilities.nativeModuleAvailable
          ? 'Call Screening role was not granted.'
          : 'Requires EAS native build (unavailable in Expo Go / Web).',
    );
  };

  const handleEnableDialerRole = async () => {
    const granted = await requestDialerRole();
    const latest = await getRoleStatus();
    setRoleStatus(latest);
    setTelecomNote(
      granted
        ? 'Default phone app role enabled.'
        : capabilities.nativeModuleAvailable
          ? 'Default dialer role was not granted.'
          : 'Requires EAS native build (unavailable in Expo Go / Web).',
    );
  };

  const handleDialCcf = async (activate: boolean) => {
    try {
      const mmi = buildCcfMmiCodes(carrier, screeningDid);
      const code = activate ? mmi.activateAll : mmi.deactivateAll;
      const ok = await dialMmiCode(code);
      setTelecomNote(
        ok
          ? `${activate ? 'Dialing activation' : 'Dialing deactivation'} code ${code}…`
          : `Could not open dialer for ${code}.`,
      );
    } catch (err: any) {
      setTelecomNote(err?.message || 'Enter a valid screening number first.');
    }
  };

  const handleResetUrl = () => {
    setBackendUrlOverride(null);
    setUrlInput(DEFAULT_API_BASE_URL);
    setServerOk(null);
    setServerMsg(`Reset to ${DEFAULT_API_BASE_URL}`);
  };

  const handleGrantContacts = async () => {
    if (Platform.OS === 'web') {
      setContactsNote('Contacts import works on Android and iOS devices.');
      return;
    }
    try {
      const perm = await Contacts.requestPermissionsAsync();
      setContactsNote(
        perm.status === 'granted'
          ? 'Contacts access enabled. Open the Contacts tab to browse.'
          : 'Contacts permission was declined.',
      );
    } catch (err: any) {
      setContactsNote(err?.message || 'Unable to request contacts permission.');
    }
  };

  const handleReplayOnboarding = () => {
    resetOnboarding();
    router.replace('/onboarding');
  };

  const handleClearCalls = () => {
    Alert.alert(
      'Clear saved call reports?',
      `Removes ${callSessions.length} local call report(s) from this device.`,
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Clear', style: 'destructive', onPress: clearCallSessions },
      ],
    );
  };

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        {/* Header */}
        <Text style={[styles.title, { color: colors.onSurface }]}>Settings</Text>

        {/* Appearance Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            Appearance
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            <View style={styles.appearanceBody}>
              <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                Theme
              </Text>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                Switch between light, dark, or match your phone.
              </Text>
              <View
                style={[
                  styles.segmentedTrack,
                  { backgroundColor: colors.surfaceContainer },
                ]}
              >
                {(['light', 'dark', 'system'] as ThemeMode[]).map((mode) => {
                  const active = themeMode === mode;
                  return (
                    <Pressable
                      key={mode}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      onPress={() => setThemeMode(mode)}
                      style={[
                        styles.segmentedPill,
                        active && { backgroundColor: colors.primary },
                      ]}
                    >
                      <Text
                        style={[
                          styles.segmentedText,
                          {
                            color: active ? colors.onPrimary : colors.onSurfaceVariant,
                            fontWeight: active ? '600' : '500',
                          },
                        ]}
                      >
                        {mode.charAt(0).toUpperCase() + mode.slice(1)}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>
          </View>
        </View>

        {/* Account Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            Account
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            {isAuthenticatedV2 ? (
              <>
                <View style={styles.row}>
                  <View style={styles.rowText}>
                    <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                      {v2Profile?.full_name || user?.name || 'Verified Account'}
                    </Text>
                    <Text style={[styles.rowSub, { color: callGreen }]}>
                      Verified · {v2Profile?.phone_number || user?.identifier}
                    </Text>
                  </View>
                </View>
                <View
                  style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
                />
                <Pressable
                  accessibilityRole="button"
                  disabled={syncingContacts}
                  onPress={handleSyncContacts}
                  style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
                >
                  <View style={styles.rowText}>
                    <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                      {syncingContacts ? 'Syncing trusted contacts…' : 'Sync trusted contacts'}
                    </Text>
                    <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                      {v2Profile?.contacts?.length ?? trustedPhones.length} synced with backend
                    </Text>
                  </View>
                  <ChevronRight color={colors.onSurfaceVariant} />
                </Pressable>
                <View
                  style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
                />
                <Pressable
                  accessibilityRole="button"
                  onPress={() => signOutV2(false)}
                  style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
                >
                  <Text style={[styles.rowTitle, { color: colors.error }]}>
                    Sign out
                  </Text>
                  <ChevronRight color={colors.error} />
                </Pressable>
              </>
            ) : (
              <>
                {user ? (
                  <>
                    <View style={styles.row}>
                      <View style={styles.rowText}>
                        <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                          {user.name}
                        </Text>
                        <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                          Local profile · {user.identifier}
                        </Text>
                      </View>
                      <Pressable
                        accessibilityRole="button"
                        onPress={() => setOtpOpen((prev) => !prev)}
                      >
                        <Text style={[styles.rowAction, { color: colors.primary }]}>
                          {otpOpen ? 'Close' : 'Verify OTP'}
                        </Text>
                      </Pressable>
                    </View>
                    <View
                      style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
                    />
                    <Pressable
                      accessibilityRole="button"
                      onPress={signOutLocal}
                      style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
                    >
                      <Text style={[styles.rowTitle, { color: colors.error }]}>
                        Remove local profile
                      </Text>
                      <ChevronRight color={colors.error} />
                    </Pressable>
                  </>
                ) : (
                  <Pressable
                    accessibilityRole="button"
                    onPress={() => setOtpOpen((prev) => !prev)}
                    style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
                  >
                    <View style={styles.rowText}>
                      <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                        Using as Guest
                      </Text>
                      <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                        Tap to sign in with phone OTP & sync contacts
                      </Text>
                    </View>
                    <Text style={[styles.rowAction, { color: colors.primary }]}>
                      {otpOpen ? 'Close' : 'Sign in'}
                    </Text>
                  </Pressable>
                )}
                {otpOpen ? (
                  <View style={styles.rowColumn}>
                    <TextInput
                      value={otpPhoneInput}
                      onChangeText={setOtpPhoneInput}
                      placeholder="Phone number (e.g., +91 98765 43210)"
                      placeholderTextColor={colors.onSurfaceVariant}
                      keyboardType="phone-pad"
                      style={[
                        styles.tonalInput,
                        { color: colors.onSurface, backgroundColor: colors.surfaceContainer },
                      ]}
                    />
                    {otpPhoneE164 ? (
                      <TextInput
                        value={otpCodeInput}
                        onChangeText={setOtpCodeInput}
                        placeholder="Enter 6-digit OTP"
                        placeholderTextColor={colors.onSurfaceVariant}
                        keyboardType="number-pad"
                        style={[
                          styles.tonalInput,
                          { color: colors.onSurface, backgroundColor: colors.surfaceContainer },
                        ]}
                      />
                    ) : null}
                    {otpStatus ? (
                      <Text style={[styles.rowSub, { color: colors.primary }]}>
                        {otpStatus}
                      </Text>
                    ) : null}
                    <View style={styles.btnRow}>
                      <Pressable
                        accessibilityRole="button"
                        disabled={otpBusy}
                        onPress={otpPhoneE164 ? handleVerifyInlineOtp : handleRequestInlineOtp}
                        style={[styles.primaryPillFlex, { backgroundColor: colors.primary, opacity: otpBusy ? 0.65 : 1 }]}
                      >
                        <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                          {otpBusy ? 'Working…' : otpPhoneE164 ? 'Verify code' : 'Send OTP'}
                        </Text>
                      </Pressable>
                      {otpPhoneE164 ? (
                        <Pressable
                          accessibilityRole="button"
                          disabled={otpBusy}
                          onPress={handleRequestInlineOtp}
                          style={[styles.secondaryPillFlex, { backgroundColor: colors.surfaceContainer }]}
                        >
                          <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                            Resend
                          </Text>
                        </Pressable>
                      ) : null}
                    </View>
                  </View>
                ) : null}
              </>
            )}
          </View>
        </View>

        {/* Languages & Trusted Contacts Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            Protection
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            <View style={styles.rowColumn}>
              <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                Voice & scam detection language
              </Text>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                Tagged on uploaded voice-note checks ({detectionLanguage} selected)
              </Text>
              <View style={styles.chipRow}>
                {LANGUAGES.map((lang) => {
                  const active = detectionLanguage === lang;
                  return (
                    <Pressable
                      key={lang}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      onPress={() => setDetectionLanguage(lang)}
                      style={[
                        styles.langChip,
                        {
                          backgroundColor: active
                            ? colors.primaryContainer
                            : colors.surfaceContainer,
                        },
                      ]}
                    >
                      <Text
                        style={[
                          styles.langChipText,
                          {
                            color: active ? colors.primary : colors.onSurface,
                            fontWeight: active ? '600' : '500',
                          },
                        ]}
                      >
                        {lang}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>

            <View
              style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
            />

            <Pressable
              accessibilityRole="button"
              onPress={handleGrantContacts}
              style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
            >
              <View style={styles.rowText}>
                <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                  Trusted contacts
                </Text>
                <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                  {trustedPhones.length > 0
                    ? `${trustedPhones.length} saved · Tap to refresh device access`
                    : 'Allow contacts access to mark trusted callers'}
                </Text>
              </View>
              <ChevronRight color={colors.onSurfaceVariant} />
            </Pressable>

            {contactsNote ? (
              <Text
                style={[
                  styles.inlineNote,
                  { color: colors.primary },
                ]}
              >
                {contactsNote}
              </Text>
            ) : null}
          </View>
        </View>

        {/* Backend URL / Status Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            Server
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            <View style={styles.rowColumn}>
              <View style={styles.serverHeader}>
                <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                  Backend URL
                </Text>
                {serverOk !== null ? (
                  <View style={styles.statusInline}>
                    <View
                      style={[
                        styles.statusDot,
                        { backgroundColor: serverOk ? callGreen : colors.error },
                      ]}
                    />
                    <Text
                      style={[
                        styles.statusLabel,
                        { color: serverOk ? callGreen : colors.error },
                      ]}
                    >
                      {serverOk ? 'Online' : 'Offline'}
                    </Text>
                  </View>
                ) : null}
              </View>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                Use your PC Wi-Fi address or cloud endpoint.
              </Text>
              <TextInput
                value={urlInput}
                onChangeText={setUrlInput}
                autoCapitalize="none"
                autoCorrect={false}
                placeholder={DEFAULT_API_BASE_URL}
                placeholderTextColor={colors.onSurfaceVariant}
                style={[
                  styles.tonalInput,
                  {
                    color: colors.onSurface,
                    backgroundColor: colors.surfaceContainer,
                  },
                ]}
              />
              {serverMsg ? (
                <Text
                  style={[
                    styles.rowSub,
                    {
                      color:
                        serverOk === true
                          ? callGreen
                          : serverOk === false
                            ? colors.error
                            : colors.onSurfaceVariant,
                    },
                  ]}
                >
                  {serverMsg}
                </Text>
              ) : null}
              <View style={styles.btnRow}>
                <Pressable
                  accessibilityRole="button"
                  disabled={testing}
                  onPress={handleSaveAndTest}
                  style={({ pressed }) => [
                    styles.primaryPillFlex,
                    {
                      backgroundColor: colors.primary,
                      opacity: testing ? 0.65 : pressed ? 0.88 : 1,
                    },
                  ]}
                >
                  {testing ? (
                    <ActivityIndicator color={colors.onPrimary} size="small" />
                  ) : (
                    <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                      Save & test
                    </Text>
                  )}
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  onPress={handleResetUrl}
                  style={({ pressed }) => [
                    styles.secondaryPillFlex,
                    {
                      backgroundColor: colors.surfaceContainer,
                      opacity: pressed ? 0.84 : 1,
                    },
                  ]}
                >
                  <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                    Reset
                  </Text>
                </Pressable>
              </View>
            </View>
          </View>
        </View>

        {/* Call Protection & Routing (R4) Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            Call Screening & Routing
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            <View style={styles.rowColumn}>
              <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                Native device integration
              </Text>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                {capabilities.nativeModuleAvailable
                  ? roleStatus?.note || 'Native HahlouTelecom bridge active.'
                  : 'Running in Expo Go / Web mode — build via EAS / expo prebuild to enable CallScreeningService & CallKit.'}
              </Text>
              {Platform.OS === 'android' ? (
                <View style={styles.btnRow}>
                  <Pressable
                    accessibilityRole="button"
                    onPress={handleEnableScreeningRole}
                    style={[
                      styles.primaryPillFlex,
                      {
                        backgroundColor: roleStatus?.callScreeningHeld
                          ? colors.primaryContainer
                          : colors.primary,
                      },
                    ]}
                  >
                    <Text
                      style={[
                        styles.primaryPillText,
                        {
                          color: roleStatus?.callScreeningHeld
                            ? colors.primary
                            : colors.onPrimary,
                        },
                      ]}
                    >
                      {roleStatus?.callScreeningHeld ? 'Screening active' : 'Call Screening'}
                    </Text>
                  </Pressable>
                  <Pressable
                    accessibilityRole="button"
                    onPress={handleEnableDialerRole}
                    style={[
                      styles.secondaryPillFlex,
                      { backgroundColor: colors.surfaceContainer },
                    ]}
                  >
                    <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                      {roleStatus?.defaultDialerHeld ? 'Default Dialer' : 'Dialer role'}
                    </Text>
                  </Pressable>
                </View>
              ) : null}
            </View>

            <View
              style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
            />

            <View style={styles.rowColumn}>
              <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                Carrier Conditional Call Forwarding
              </Text>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                Forward unanswered or declined unknown calls to Hahlou’s cloud voice screener.
              </Text>
              <View style={styles.chipRow}>
                {CARRIERS.map((c) => {
                  const active = carrier === c.id;
                  return (
                    <Pressable
                      key={c.id}
                      accessibilityRole="button"
                      onPress={() => setCarrier(c.id)}
                      style={[
                        styles.langChip,
                        {
                          backgroundColor: active
                            ? colors.primaryContainer
                            : colors.surfaceContainer,
                        },
                      ]}
                    >
                      <Text
                        style={[
                          styles.langChipText,
                          { color: active ? colors.primary : colors.onSurface },
                        ]}
                      >
                        {c.label}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
              <TextInput
                value={screeningDid}
                onChangeText={setScreeningDid}
                placeholder="Hahlou Screening DID (e.g., 08071173006)"
                placeholderTextColor={colors.onSurfaceVariant}
                keyboardType="phone-pad"
                style={[
                  styles.tonalInput,
                  { color: colors.onSurface, backgroundColor: colors.surfaceContainer },
                ]}
              />
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                {(() => {
                  try {
                    return buildCcfMmiCodes(carrier, screeningDid).dualSimHint;
                  } catch {
                    return 'Enter a valid screening DID to generate carrier MMI codes.';
                  }
                })()}
              </Text>
              {telecomNote ? (
                <Text style={[styles.rowSub, { color: colors.primary }]}>
                  {telecomNote}
                </Text>
              ) : null}
              <View style={styles.btnRow}>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => handleDialCcf(true)}
                  style={[styles.primaryPillFlex, { backgroundColor: colors.primary }]}
                >
                  <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                    Activate forwarding
                  </Text>
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => handleDialCcf(false)}
                  style={[styles.secondaryPillFlex, { backgroundColor: colors.surfaceContainer }]}
                >
                  <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                    Disable
                  </Text>
                </Pressable>
              </View>
            </View>
          </View>
        </View>

        {/* General & Privacy Group */}
        <View style={styles.section}>
          <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
            General
          </Text>
          <View style={[styles.groupCard, { backgroundColor: colors.surfaceLow }]}>
            <Pressable
              accessibilityRole="button"
              onPress={handleReplayOnboarding}
              style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
            >
              <View style={styles.rowText}>
                <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                  Replay onboarding
                </Text>
                <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                  View the welcome guide again
                </Text>
              </View>
              <ChevronRight color={colors.onSurfaceVariant} />
            </Pressable>

            <View
              style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
            />

            <Pressable
              accessibilityRole="button"
              disabled={callSessions.length === 0}
              onPress={handleClearCalls}
              style={({ pressed }) => [
                styles.row,
                { opacity: callSessions.length === 0 ? 0.45 : pressed ? 0.7 : 1 },
              ]}
            >
              <View style={styles.rowText}>
                <Text style={[styles.rowTitle, { color: colors.error }]}>
                  Clear saved call reports
                </Text>
                <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                  {callSessions.length} report{callSessions.length === 1 ? '' : 's'} on this device
                </Text>
              </View>
            </Pressable>
          </View>
        </View>

        {/* Quiet Privacy Note */}
        <Text style={[styles.footerNote, { color: colors.onSurfaceVariant }]}>
          Detection only runs when you start a 15-second call check or pick a voice note. Android and iOS restrict third-party apps from tapping regular SIM call audio directly.
        </Text>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  content: {
    paddingHorizontal: 20,
    paddingTop: 18,
    paddingBottom: 44,
    gap: 20,
  },
  title: {
    fontSize: 28,
    fontWeight: '600',
    letterSpacing: -0.5,
  },
  section: {
    gap: 8,
  },
  sectionLabel: {
    fontSize: 13,
    fontWeight: '600',
    paddingHorizontal: 6,
  },
  groupCard: {
    borderRadius: 20,
    overflow: 'hidden',
  },
  appearanceBody: {
    padding: 18,
    gap: 10,
  },
  segmentedTrack: {
    flexDirection: 'row',
    borderRadius: 9999,
    padding: 4,
    gap: 4,
    marginTop: 4,
  },
  segmentedPill: {
    flex: 1,
    borderRadius: 9999,
    paddingVertical: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  segmentedText: {
    fontSize: 14,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 18,
    paddingVertical: 16,
    gap: 12,
  },
  rowColumn: {
    paddingHorizontal: 18,
    paddingVertical: 16,
    gap: 10,
  },
  rowText: {
    flex: 1,
    gap: 2,
  },
  rowTitle: {
    fontSize: 16,
    fontWeight: '500',
  },
  rowSub: {
    fontSize: 13,
    lineHeight: 18,
  },
  rowAction: {
    fontSize: 14,
    fontWeight: '600',
  },
  divider: {
    height: StyleSheet.hairlineWidth,
    marginLeft: 18,
    marginRight: 18,
  },
  chipRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 2,
  },
  langChip: {
    borderRadius: 9999,
    paddingHorizontal: 12,
    paddingVertical: 6,
  },
  langChipText: {
    fontSize: 13,
    fontWeight: '500',
  },
  inlineNote: {
    fontSize: 13,
    paddingHorizontal: 18,
    paddingBottom: 14,
    marginTop: -6,
  },
  serverHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  statusInline: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  statusDot: {
    width: 8,
    height: 8,
    borderRadius: 9999,
  },
  statusLabel: {
    fontSize: 12,
    fontWeight: '600',
  },
  tonalInput: {
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 14,
  },
  btnRow: {
    flexDirection: 'row',
    gap: 10,
    marginTop: 2,
  },
  primaryPillFlex: {
    flex: 2,
    borderRadius: 9999,
    paddingVertical: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  primaryPillText: {
    fontSize: 14,
    fontWeight: '600',
  },
  secondaryPillFlex: {
    flex: 1,
    borderRadius: 9999,
    paddingVertical: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  secondaryPillText: {
    fontSize: 14,
    fontWeight: '600',
  },
  footerNote: {
    fontSize: 12,
    lineHeight: 18,
    paddingHorizontal: 6,
  },
});
