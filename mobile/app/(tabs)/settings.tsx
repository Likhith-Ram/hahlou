/**
 * app/(tabs)/settings.tsx — Theme, Account, Backend Server, Contacts, and OS limits.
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

import { EditorialHeader } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp, type ThemeMode } from '@/context/AppContext';
import {
  ApiError,
  DEFAULT_API_BASE_URL,
  checkHealth,
  getApiBaseUrl,
} from '@/services/api';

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
    callSessions,
    clearCallSessions,
  } = useApp();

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
      setServerMsg('Enter a valid URL starting with http:// or https://');
      return;
    }
    setBackendUrlOverride(cleaned === DEFAULT_API_BASE_URL ? null : cleaned);
    setTesting(true);
    setServerMsg(null);
    setServerOk(null);
    try {
      const h = await checkHealth();
      setServerOk(true);
      setServerMsg(`Connected (${h.status}, model_loaded: ${h.model_loaded})`);
    } catch (err: any) {
      setServerOk(false);
      setServerMsg(
        err instanceof ApiError
          ? err.detail
          : `Failed to reach ${getApiBaseUrl()}`,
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
          ? 'Contacts access granted. Open the Contacts tab to browse.'
          : 'Contacts permission denied.',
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
      `Removes ${callSessions.length} local post-call report(s) from this device.`,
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
      <EditorialHeader title="Settings" rightText={resolvedTheme.toUpperCase()} />

      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        {/* Appearance */}
        <View
          style={[
            styles.card,
            { backgroundColor: colors.surfaceLow, borderColor: colors.outlineVariant },
          ]}
        >
          <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
            Appearance
          </Text>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Choose bright, dark, or match your device theme.
          </Text>
          <View style={styles.segmentRow}>
            {(['system', 'light', 'dark'] as ThemeMode[]).map((mode) => {
              const active = themeMode === mode;
              return (
                <Pressable
                  key={mode}
                  accessibilityRole="button"
                  onPress={() => setThemeMode(mode)}
                  style={[
                    styles.segmentBtn,
                    {
                      borderColor: active ? colors.primary : colors.outlineVariant,
                      backgroundColor: active
                        ? colors.primary
                        : colors.surfaceLowest,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.segmentText,
                      { color: active ? colors.onPrimary : colors.onSurface },
                    ]}
                  >
                    {mode.charAt(0).toUpperCase() + mode.slice(1)}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        {/* Account */}
        <View
          style={[
            styles.card,
            { backgroundColor: colors.surfaceLow, borderColor: colors.outlineVariant },
          ]}
        >
          <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
            Account
          </Text>
          {user ? (
            <>
              <Text style={[styles.bodyStrong, { color: colors.onSurface }]}>
                {user.name}
              </Text>
              <Text style={[styles.metaMono, { color: colors.onSurfaceVariant }]}>
                {user.identifier}
              </Text>
              <Pressable
                accessibilityRole="button"
                onPress={signOutLocal}
                style={[styles.outlineBtn, { borderColor: colors.outlineVariant }]}
              >
                <Text style={[styles.outlineBtnText, { color: colors.error }]}>
                  Sign out
                </Text>
              </Pressable>
            </>
          ) : (
            <>
              <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                Using Hahlou as Guest (local v1 profile).
              </Text>
              <Pressable
                accessibilityRole="button"
                onPress={handleReplayOnboarding}
                style={[styles.outlineBtn, { borderColor: colors.primary }]}
              >
                <Text style={[styles.outlineBtnText, { color: colors.primary }]}>
                  Create account / Log in
                </Text>
              </Pressable>
            </>
          )}
        </View>

        {/* Backend Server */}
        <View
          style={[
            styles.card,
            { backgroundColor: colors.surfaceLow, borderColor: colors.outlineVariant },
          ]}
        >
          <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
            Backend server
          </Text>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Must match your PC Wi-Fi IP (e.g. http://192.168.0.36:8000) or cloud URL.
          </Text>
          <TextInput
            value={urlInput}
            onChangeText={setUrlInput}
            autoCapitalize="none"
            autoCorrect={false}
            placeholder={DEFAULT_API_BASE_URL}
            placeholderTextColor={colors.outline}
            style={[
              styles.input,
              {
                color: colors.onSurface,
                borderColor: colors.outlineVariant,
                backgroundColor: colors.surfaceLowest,
              },
            ]}
          />
          {serverMsg ? (
            <Text
              style={[
                styles.metaMono,
                {
                  color:
                    serverOk === true
                      ? colors.primary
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
              style={[
                styles.primaryFlexBtn,
                { backgroundColor: colors.primary },
              ]}
            >
              {testing ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  Save & test
                </Text>
              )}
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={handleResetUrl}
              style={[styles.outlineFlexBtn, { borderColor: colors.outlineVariant }]}
            >
              <Text style={[styles.outlineBtnText, { color: colors.onSurface }]}>
                Reset
              </Text>
            </Pressable>
          </View>
        </View>

        {/* Data & Contacts */}
        <View
          style={[
            styles.card,
            { backgroundColor: colors.surfaceLow, borderColor: colors.outlineVariant },
          ]}
        >
          <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
            Contacts & data
          </Text>
          <Pressable
            accessibilityRole="button"
            onPress={handleGrantContacts}
            style={[styles.outlineBtn, { borderColor: colors.outlineVariant }]}
          >
            <Text style={[styles.outlineBtnText, { color: colors.onSurface }]}>
              Request / refresh contacts access
            </Text>
          </Pressable>
          {contactsNote ? (
            <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
              {contactsNote}
            </Text>
          ) : null}
          <Pressable
            accessibilityRole="button"
            onPress={handleReplayOnboarding}
            style={[styles.outlineBtn, { borderColor: colors.outlineVariant }]}
          >
            <Text style={[styles.outlineBtnText, { color: colors.onSurface }]}>
              View intro card again
            </Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            disabled={callSessions.length === 0}
            onPress={handleClearCalls}
            style={[
              styles.outlineBtn,
              {
                borderColor: colors.outlineVariant,
                opacity: callSessions.length === 0 ? 0.5 : 1,
              },
            ]}
          >
            <Text style={[styles.outlineBtnText, { color: colors.error }]}>
              Clear saved call reports ({callSessions.length})
            </Text>
          </Pressable>
        </View>

        {/* Honest Platform Notes */}
        <View
          style={[
            styles.card,
            { backgroundColor: colors.surfaceLow, borderColor: colors.outlineVariant },
          ]}
        >
          <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
            Privacy & OS limits
          </Text>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            • Live detection activates only when you tap Start call on the Monitor
            screen.
          </Text>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            • Android and iOS block direct cellular SIM call audio capture for
            third-party apps; Phase 2 supports Equal AI-style cloud call-forwarding
            or in-app VoIP.
          </Text>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            • Truecaller offers no public import API. Google Phone call logs require
            a standalone Android Default Phone build.
          </Text>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  content: {
    padding: spacing.pageX,
    gap: spacing.lg,
    paddingBottom: spacing.xxxl,
  },
  card: {
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.lg,
    gap: spacing.sm,
  },
  sectionTitle: {
    ...typography.titleMd,
  },
  bodyStrong: {
    ...typography.bodyLg,
    fontWeight: '600',
  },
  metaLabel: {
    ...typography.bodyMd,
  },
  metaMono: {
    ...typography.monoSm,
  },
  segmentRow: {
    flexDirection: 'row',
    gap: spacing.sm,
    marginTop: spacing.xs,
  },
  segmentBtn: {
    flex: 1,
    paddingVertical: spacing.sm + 2,
    borderWidth: 1,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  segmentText: {
    ...typography.labelLg,
  },
  input: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2,
    ...typography.monoSm,
  },
  btnRow: {
    flexDirection: 'row',
    gap: spacing.sm,
    marginTop: spacing.xs,
  },
  primaryFlexBtn: {
    flex: 2,
    paddingVertical: spacing.sm + 2,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  primaryBtnText: {
    ...typography.labelLg,
  },
  outlineFlexBtn: {
    flex: 1,
    paddingVertical: spacing.sm + 2,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
  },
  outlineBtn: {
    paddingVertical: spacing.sm + 2,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
  },
  outlineBtnText: {
    ...typography.labelLg,
  },
});
