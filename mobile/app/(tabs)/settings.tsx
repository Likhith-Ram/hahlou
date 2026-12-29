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

import { useApp, type ThemeMode } from '@/context/AppContext';
import {
  ApiError,
  DEFAULT_API_BASE_URL,
  checkHealth,
  getApiBaseUrl,
} from '@/services/api';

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

const LANGUAGES = ['Hindi', 'Tamil', 'Telugu', 'English'];

export default function SettingsScreen() {
  const router = useRouter();
  const {
    colors,
    themeMode,
    resolvedTheme,
    setThemeMode,
    user,
    signOutLocal,
    resetOnboarding,
    backendUrlOverride,
    setBackendUrlOverride,
    trustedPhones,
    callSessions,
    clearCallSessions,
  } = useApp();

  const isDark = resolvedTheme === 'dark';
  const callGreen = isDark ? '#6DD58C' : '#146C2E';

  const [urlInput, setUrlInput] = useState(backendUrlOverride || DEFAULT_API_BASE_URL);
  const [testing, setTesting] = useState(false);
  const [serverMsg, setServerMsg] = useState<string | null>(null);
  const [serverOk, setServerOk] = useState<boolean | null>(null);
  const [contactsNote, setContactsNote] = useState<string | null>(null);

  useEffect(() => {
    setUrlInput(backendUrlOverride || DEFAULT_API_BASE_URL);
  }, [backendUrlOverride]);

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
      setServerOk(true);
      setServerMsg(h.model_loaded ? 'Connected · Ready to check' : `Connected · ${h.status}`);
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
            {user ? (
              <>
                <View style={styles.row}>
                  <View style={styles.rowText}>
                    <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                      {user.name}
                    </Text>
                    <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                      {user.identifier}
                    </Text>
                  </View>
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
                    Sign out
                  </Text>
                  <ChevronRight color={colors.error} />
                </Pressable>
              </>
            ) : (
              <Pressable
                accessibilityRole="button"
                onPress={handleReplayOnboarding}
                style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}
              >
                <View style={styles.rowText}>
                  <Text style={[styles.rowTitle, { color: colors.onSurface }]}>
                    Using as Guest
                  </Text>
                  <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                    Tap to create a local profile
                  </Text>
                </View>
                <Text style={[styles.rowAction, { color: colors.primary }]}>
                  Set up
                </Text>
              </Pressable>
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
                Languages
              </Text>
              <Text style={[styles.rowSub, { color: colors.onSurfaceVariant }]}>
                Scam phrase detection supported across four languages
              </Text>
              <View style={styles.chipRow}>
                {LANGUAGES.map((lang) => (
                  <View
                    key={lang}
                    style={[
                      styles.langChip,
                      { backgroundColor: colors.surfaceContainer },
                    ]}
                  >
                    <Text style={[styles.langChipText, { color: colors.onSurface }]}>
                      {lang}
                    </Text>
                  </View>
                ))}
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
