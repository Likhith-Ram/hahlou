/**
 * app/onboarding.tsx — Onboarding (Pixel Blue · Borderless Tonal).
 *   1. Soft neutral hero card with interactive <HahlouWordmark />
 *   2. Optional local account setup (name + phone/email)
 *   3. Optional native Contacts import (expo-contacts)
 */

import { fetchDeviceContacts } from '@/services/contacts';
import { useRouter } from 'expo-router';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { HahlouWordmark } from '@/components/HahlouLogo';
import { normalizePhoneE164, useApp } from '@/context/AppContext';
import {
  ApiError,
  requestOtpV2,
  updateMeV2,
  verifyOtpV2,
} from '@/services/api';
import {
  getTelecomCapabilities,
  syncCallDirectoryNumbers,
} from '@/services/telecomBridge';

export default function OnboardingScreen() {
  const router = useRouter();
  const {
    colors,
    user,
    trustedPhones,
    signInLocal,
    setV2AuthSession,
    syncTrustedContactsToBackend,
    completeOnboarding,
  } = useApp();

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [name, setName] = useState(user?.name ?? '');
  const [identifier, setIdentifier] = useState(user?.identifier ?? '');
  const [otpChallengeId, setOtpChallengeId] = useState<string | null>(null);
  const [otpPhoneE164, setOtpPhoneE164] = useState<string | null>(null);
  const [otpCode, setOtpCode] = useState('');
  const [otpSending, setOtpSending] = useState(false);
  const [otpVerifying, setOtpVerifying] = useState(false);
  const [otpNote, setOtpNote] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [contactsStatus, setContactsStatus] = useState<string | null>(null);

  const finish = () => {
    completeOnboarding();
    router.replace('/(tabs)');
  };

  const handleRequestOtp = async () => {
    const cleanName = name.trim();
    const cleanId = identifier.trim();
    if (!cleanName || !cleanId) {
      setFormError('Enter your name and phone number to verify with OTP.');
      return;
    }
    const phoneE164 = normalizePhoneE164(cleanId);
    if (!phoneE164) {
      setFormError('Enter a valid phone number (e.g., +91 98765 43210), or save locally below.');
      return;
    }
    setFormError(null);
    setOtpNote(null);
    setOtpSending(true);
    try {
      const res = await requestOtpV2(phoneE164, 'login');
      setOtpChallengeId(res.challenge_id);
      setOtpPhoneE164(phoneE164);
      setOtpCode('');
      setOtpNote(`6-digit code sent to ${phoneE164} (${res.delivery_status}).`);
    } catch (err: any) {
      setFormError(
        err instanceof ApiError
          ? err.detail
          : err?.message || 'Could not reach the Hahlou server. You can continue locally below.',
      );
    } finally {
      setOtpSending(false);
    }
  };

  const handleVerifyOtp = async () => {
    if (!otpPhoneE164) return;
    const cleanCode = otpCode.trim();
    if (cleanCode.length < 4) {
      setFormError('Enter the verification code sent to your phone.');
      return;
    }
    const cleanName = name.trim() || otpPhoneE164;
    setFormError(null);
    setOtpVerifying(true);
    try {
      const tokenRes = await verifyOtpV2({
        challengeId: otpChallengeId ?? undefined,
        phoneE164: otpPhoneE164,
        code: cleanCode,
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
          name: cleanName,
          identifier: otpPhoneE164,
          createdAt: new Date().toISOString(),
        },
      );
      if (name.trim()) {
        await updateMeV2(name.trim()).catch(() => {});
      }
      await syncTrustedContactsToBackend().catch(() => {});
      setOtpChallengeId(null);
      setOtpPhoneE164(null);
      setOtpNote(null);
      setStep(3);
    } catch (err: any) {
      setFormError(
        err instanceof ApiError
          ? err.detail
          : err?.message || 'Invalid or expired code.',
      );
    } finally {
      setOtpVerifying(false);
    }
  };

  const handleAccountContinue = () => {
    const cleanName = name.trim();
    const cleanId = identifier.trim();
    if (!cleanName || !cleanId) {
      setFormError('Enter your name and phone number or email to continue.');
      return;
    }
    setFormError(null);
    signInLocal(cleanName, cleanId);
    setStep(3);
  };

  const handleImportContacts = async () => {
    if (Platform.OS === 'web') {
      setContactsStatus('Contacts import is available on Android and iOS devices.');
      return;
    }
    try {
      const res = await fetchDeviceContacts(true);
      if (!res.granted) {
        setContactsStatus('Permission declined — you can enable contacts anytime in Settings.');
        return;
      }
      if (getTelecomCapabilities().nativeModuleAvailable && trustedPhones.length > 0) {
        const syncEntries = trustedPhones
          .map((p) => normalizePhoneE164(p))
          .filter((p): p is string => Boolean(p))
          .map((phoneE164) => ({
            phoneE164,
            label: 'Hahlou Trusted',
            action: 'allow' as const,
          }));
        await syncCallDirectoryNumbers(syncEntries).catch(() => {});
      }
      setContactsStatus(`All set — ${res.contacts.length} contacts are ready in your Contacts tab.`);
    } catch (err: any) {
      setContactsStatus(err?.message || 'Could not read contacts right now.');
    }
  };

  return (
    <SafeAreaView style={[styles.safeArea, { backgroundColor: colors.background }]}>
      <ScrollView
        contentContainerStyle={styles.scrollContent}
        keyboardShouldPersistTaps="handled"
      >
        {/* Minimal Tonal Step Indicator */}
        <View style={styles.progressRow}>
          {[1, 2, 3].map((idx) => (
            <View
              key={idx}
              style={[
                styles.progressBar,
                {
                  backgroundColor:
                    idx <= step ? colors.primary : colors.surfaceContainer,
                },
              ]}
            />
          ))}
        </View>

        {step === 1 ? (
          <View style={styles.stepWrap}>
            <View style={[styles.heroCard, { backgroundColor: colors.surfaceLow }]}>
              <View style={styles.logoBlock}>
                <HahlouWordmark maxWidth={248} interactive={false} showStatus={false} />
              </View>

              <Text style={[styles.heroTitle, { color: colors.onSurface }]}>
                Know if a voice is real before you act.
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Run a quick 15-second check on suspicious calls or voice notes across Hindi, Tamil, Telugu, and English.
              </Text>

              <View
                style={[
                  styles.calmNote,
                  { backgroundColor: colors.surfaceContainer },
                ]}
              >
                <Text style={[styles.noteTitle, { color: colors.onSurface }]}>
                  Privacy first
                </Text>
                <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                  Checks only start when you tap a button. Because mobile OSes restrict SIM call audio for third-party apps, live checks run in protected sessions or on uploaded clips.
                </Text>
              </View>
            </View>

            <View style={styles.actions}>
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(2)}
                style={({ pressed }) => [
                  styles.primaryPill,
                  { backgroundColor: colors.primary, opacity: pressed ? 0.88 : 1 },
                ]}
              >
                <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                  Get started
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={finish}
                style={({ pressed }) => [
                  styles.secondaryPill,
                  {
                    backgroundColor: colors.surfaceContainer,
                    opacity: pressed ? 0.84 : 1,
                  },
                ]}
              >
                <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                  Skip for now
                </Text>
              </Pressable>
            </View>
          </View>
        ) : null}

        {step === 2 ? (
          <View style={styles.stepWrap}>
            <View style={styles.headerBlock}>
              <Text style={[styles.stepTag, { color: colors.primary }]}>
                Step 2 of 3
              </Text>
              <Text style={[styles.pageTitle, { color: colors.onSurface }]}>
                Set up your profile
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Verify your phone via OTP to sync trusted callers and call sessions, or continue locally on this device.
              </Text>
            </View>

            <View style={[styles.formCard, { backgroundColor: colors.surfaceLow }]}>
              <View style={styles.field}>
                <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>
                  Full name
                </Text>
                <TextInput
                  value={name}
                  onChangeText={setName}
                  placeholder="e.g., Likhith Ram"
                  placeholderTextColor={colors.onSurfaceVariant}
                  autoCapitalize="words"
                  style={[
                    styles.tonalInput,
                    {
                      color: colors.onSurface,
                      backgroundColor: colors.surfaceContainer,
                    },
                  ]}
                />
              </View>

              <View style={styles.field}>
                <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>
                  Phone or email
                </Text>
                <TextInput
                  value={identifier}
                  onChangeText={(text) => {
                    setIdentifier(text);
                    if (otpPhoneE164) {
                      setOtpPhoneE164(null);
                      setOtpChallengeId(null);
                      setOtpCode('');
                      setOtpNote(null);
                    }
                  }}
                  placeholder="e.g., +91 98765 43210"
                  placeholderTextColor={colors.onSurfaceVariant}
                  autoCapitalize="none"
                  keyboardType="default"
                  style={[
                    styles.tonalInput,
                    {
                      color: colors.onSurface,
                      backgroundColor: colors.surfaceContainer,
                    },
                  ]}
                />
              </View>

              {otpPhoneE164 ? (
                <View style={styles.field}>
                  <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>
                    Verification code
                  </Text>
                  <TextInput
                    value={otpCode}
                    onChangeText={setOtpCode}
                    placeholder="6-digit OTP"
                    placeholderTextColor={colors.onSurfaceVariant}
                    keyboardType="number-pad"
                    maxLength={8}
                    style={[
                      styles.tonalInput,
                      {
                        color: colors.onSurface,
                        backgroundColor: colors.surfaceContainer,
                      },
                    ]}
                  />
                  {otpNote ? (
                    <Text style={[styles.smallCopy, { color: colors.primary }]}>
                      {otpNote}
                    </Text>
                  ) : null}
                </View>
              ) : null}

              {formError ? (
                <Text style={[styles.errorText, { color: colors.error }]}>
                  {formError}
                </Text>
              ) : null}
            </View>

            <View style={styles.actions}>
              {otpPhoneE164 ? (
                <>
                  <Pressable
                    accessibilityRole="button"
                    disabled={otpVerifying}
                    onPress={handleVerifyOtp}
                    style={({ pressed }) => [
                      styles.primaryPill,
                      {
                        backgroundColor: colors.primary,
                        opacity: otpVerifying ? 0.65 : pressed ? 0.88 : 1,
                      },
                    ]}
                  >
                    {otpVerifying ? (
                      <ActivityIndicator color={colors.onPrimary} />
                    ) : (
                      <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                        Verify & sign in
                      </Text>
                    )}
                  </Pressable>
                  <Pressable
                    accessibilityRole="button"
                    disabled={otpSending}
                    onPress={handleRequestOtp}
                    style={({ pressed }) => [
                      styles.secondaryPill,
                      {
                        backgroundColor: colors.surfaceContainer,
                        opacity: otpSending ? 0.65 : pressed ? 0.84 : 1,
                      },
                    ]}
                  >
                    <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                      {otpSending ? 'Sending…' : 'Resend OTP'}
                    </Text>
                  </Pressable>
                </>
              ) : (
                <>
                  <Pressable
                    accessibilityRole="button"
                    disabled={otpSending}
                    onPress={handleRequestOtp}
                    style={({ pressed }) => [
                      styles.primaryPill,
                      {
                        backgroundColor: colors.primary,
                        opacity: otpSending ? 0.65 : pressed ? 0.88 : 1,
                      },
                    ]}
                  >
                    {otpSending ? (
                      <ActivityIndicator color={colors.onPrimary} />
                    ) : (
                      <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                        Verify phone with OTP
                      </Text>
                    )}
                  </Pressable>
                  <Pressable
                    accessibilityRole="button"
                    onPress={handleAccountContinue}
                    style={({ pressed }) => [
                      styles.secondaryPill,
                      {
                        backgroundColor: colors.surfaceContainer,
                        opacity: pressed ? 0.84 : 1,
                      },
                    ]}
                  >
                    <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                      Save locally & continue
                    </Text>
                  </Pressable>
                </>
              )}
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(3)}
                style={({ pressed }) => [
                  styles.secondaryPill,
                  {
                    backgroundColor: colors.surfaceLow,
                    opacity: pressed ? 0.84 : 1,
                  },
                ]}
              >
                <Text style={[styles.secondaryPillText, { color: colors.onSurfaceVariant }]}>
                  Continue as guest
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(1)}
                style={styles.textBtn}
              >
                <Text style={[styles.backText, { color: colors.onSurfaceVariant }]}>
                  Back
                </Text>
              </Pressable>
            </View>
          </View>
        ) : null}

        {step === 3 ? (
          <View style={styles.stepWrap}>
            <View style={styles.headerBlock}>
              <Text style={[styles.stepTag, { color: colors.primary }]}>
                Step 3 of 3
              </Text>
              <Text style={[styles.pageTitle, { color: colors.onSurface }]}>
                Bring in your contacts
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Keep familiar people one tap away and mark trusted callers easily.
              </Text>
            </View>

            <View style={[styles.infoCard, { backgroundColor: colors.surfaceLow }]}>
              <Text style={[styles.cardTitle, { color: colors.onSurface }]}>
                What works right now
              </Text>
              <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                • Phone contacts on Android and iOS import directly with your permission.
              </Text>
              <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                • You can always change contact access later in Settings.
              </Text>
            </View>

            {contactsStatus ? (
              <View
                style={[
                  styles.statusBox,
                  { backgroundColor: colors.surfaceContainer },
                ]}
              >
                <Text style={[styles.smallCopy, { color: colors.onSurface }]}>
                  {contactsStatus}
                </Text>
              </View>
            ) : null}

            <View style={styles.actions}>
              <Pressable
                accessibilityRole="button"
                onPress={handleImportContacts}
                style={({ pressed }) => [
                  styles.primaryPill,
                  { backgroundColor: colors.primary, opacity: pressed ? 0.88 : 1 },
                ]}
              >
                <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                  Allow contacts access
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={finish}
                style={({ pressed }) => [
                  styles.secondaryPill,
                  {
                    backgroundColor: colors.surfaceContainer,
                    opacity: pressed ? 0.84 : 1,
                  },
                ]}
              >
                <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                  Open Hahlou
                </Text>
              </Pressable>
            </View>
          </View>
        ) : null}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  scrollContent: {
    flexGrow: 1,
    paddingHorizontal: 20,
    paddingVertical: 24,
    justifyContent: 'space-between',
    gap: 24,
  },
  progressRow: {
    flexDirection: 'row',
    gap: 8,
  },
  progressBar: {
    flex: 1,
    height: 4,
    borderRadius: 9999,
  },
  stepWrap: {
    flex: 1,
    justifyContent: 'space-between',
    gap: 24,
  },
  heroCard: {
    borderRadius: 24,
    padding: 24,
    gap: 18,
  },
  logoBlock: {
    paddingBottom: 4,
  },
  heroTitle: {
    fontSize: 30,
    fontWeight: '600',
    lineHeight: 36,
    letterSpacing: -0.7,
  },
  headerBlock: {
    gap: 8,
    paddingHorizontal: 4,
  },
  stepTag: {
    fontSize: 13,
    fontWeight: '600',
  },
  pageTitle: {
    fontSize: 28,
    fontWeight: '600',
    lineHeight: 34,
    letterSpacing: -0.5,
  },
  bodyCopy: {
    fontSize: 15,
    lineHeight: 22,
  },
  smallCopy: {
    fontSize: 13,
    lineHeight: 19,
  },
  calmNote: {
    borderRadius: 16,
    padding: 16,
    gap: 6,
  },
  noteTitle: {
    fontSize: 14,
    fontWeight: '600',
  },
  formCard: {
    borderRadius: 20,
    padding: 20,
    gap: 16,
  },
  field: {
    gap: 8,
  },
  fieldLabel: {
    fontSize: 14,
    fontWeight: '600',
  },
  tonalInput: {
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 14,
    fontSize: 15,
  },
  errorText: {
    fontSize: 13,
    fontWeight: '500',
  },
  infoCard: {
    borderRadius: 20,
    padding: 20,
    gap: 10,
  },
  cardTitle: {
    fontSize: 16,
    fontWeight: '600',
  },
  statusBox: {
    borderRadius: 16,
    padding: 16,
  },
  actions: {
    gap: 10,
  },
  primaryPill: {
    width: '100%',
    paddingVertical: 16,
    borderRadius: 9999,
    alignItems: 'center',
  },
  primaryPillText: {
    fontSize: 15,
    fontWeight: '600',
  },
  secondaryPill: {
    width: '100%',
    paddingVertical: 15,
    borderRadius: 9999,
    alignItems: 'center',
  },
  secondaryPillText: {
    fontSize: 15,
    fontWeight: '600',
  },
  textBtn: {
    alignItems: 'center',
    paddingVertical: 8,
  },
  backText: {
    fontSize: 14,
    fontWeight: '500',
  },
});
