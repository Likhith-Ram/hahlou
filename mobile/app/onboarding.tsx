/**
 * app/onboarding.tsx — Linear 3-step intro flow:
 *   1. Hahlou intro card (AI voice deepfake & scam shield)
 *   2. Optional local account setup (name + phone/email)
 *   3. Optional real native Contacts import (expo-contacts; no fake Truecaller scraping)
 */

import { fetchDeviceContacts } from '@/services/contacts';
import { useRouter } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import React, { useState } from 'react';
import {
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { FlatWaveform } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';

export default function OnboardingScreen() {
  const router = useRouter();
  const { colors, user, signInLocal, completeOnboarding } = useApp();

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [name, setName] = useState(user?.name ?? '');
  const [identifier, setIdentifier] = useState(user?.identifier ?? '');
  const [formError, setFormError] = useState<string | null>(null);
  const [contactsStatus, setContactsStatus] = useState<string | null>(null);

  const finish = () => {
    completeOnboarding();
    router.replace('/(tabs)');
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
        setContactsStatus('Permission denied — you can import contacts anytime in Settings.');
        return;
      }
      setContactsStatus(`Ready — ${res.contacts.length} contacts available in the Contacts tab.`);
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
        {/* Step Progress */}
        <View style={styles.progressRow}>
          {[1, 2, 3].map((idx) => (
            <View
              key={idx}
              style={[
                styles.progressBar,
                {
                  backgroundColor:
                    idx <= step ? colors.primary : colors.outlineVariant,
                },
              ]}
            />
          ))}
        </View>

        {step === 1 ? (
          <View style={styles.stepWrap}>
            <View
              style={[
                styles.heroCard,
                {
                  backgroundColor: colors.surfaceLow,
                  borderColor: colors.outlineVariant,
                },
              ]}
            >
              <View style={styles.brandRow}>
                <View
                  style={[
                    styles.shieldBadge,
                    { backgroundColor: colors.primary },
                  ]}
                >
                  <SymbolView
                    name={{ ios: 'shield.fill', android: 'shield', web: 'shield' }}
                    tintColor={colors.onPrimary}
                    size={20}
                  />
                </View>
                <Text style={[styles.brandName, { color: colors.onSurface }]}>
                  Hahlou
                </Text>
              </View>

              <Text style={[styles.heroTitle, { color: colors.onSurface }]}>
                AI voice security for real-time deepfake and scam calls.
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Screen callers, inspect suspicious voice notes, and run protected
                check sessions with instant risk scores and transcript analysis
                across Hindi, Tamil, Telugu, and English.
              </Text>

              <View
                style={[
                  styles.waveBox,
                  { borderColor: colors.outlineVariant },
                ]}
              >
                <FlatWaveform tone="calm" height={48} />
              </View>

              <View style={styles.honestBox}>
                <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                  How detection works in v1
                </Text>
                <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                  Mobile OSes block third-party apps from tapping regular SIM call
                  audio. Detection activates when you start a protected session or
                  analyze an audio clip.
                </Text>
              </View>
            </View>

            <View style={styles.actions}>
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(2)}
                style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
              >
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  Create account / Log in
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={finish}
                style={[
                  styles.secondaryBtn,
                  { borderColor: colors.outlineVariant },
                ]}
              >
                <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
                  Continue without account
                </Text>
              </Pressable>
            </View>
          </View>
        ) : null}

        {step === 2 ? (
          <View style={styles.stepWrap}>
            <View style={styles.headerBlock}>
              <Text style={[styles.stepTag, { color: colors.primary }]}>
                Step 2 of 3 · Account
              </Text>
              <Text style={[styles.pageTitle, { color: colors.onSurface }]}>
                Set up your Hahlou profile
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Saved locally on this device in v1 (cloud OTP auth & encrypted sync
                connect next).
              </Text>
            </View>

            <View style={styles.formBlock}>
              <View style={styles.field}>
                <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                  Full name
                </Text>
                <TextInput
                  value={name}
                  onChangeText={setName}
                  placeholder="e.g., Likhith Ram"
                  placeholderTextColor={colors.outline}
                  autoCapitalize="words"
                  style={[
                    styles.input,
                    {
                      color: colors.onSurface,
                      borderColor: colors.outlineVariant,
                      backgroundColor: colors.surfaceLowest,
                    },
                  ]}
                />
              </View>

              <View style={styles.field}>
                <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                  Phone or email
                </Text>
                <TextInput
                  value={identifier}
                  onChangeText={setIdentifier}
                  placeholder="e.g., +91 98765 43210"
                  placeholderTextColor={colors.outline}
                  autoCapitalize="none"
                  keyboardType="email-address"
                  style={[
                    styles.input,
                    {
                      color: colors.onSurface,
                      borderColor: colors.outlineVariant,
                      backgroundColor: colors.surfaceLowest,
                    },
                  ]}
                />
              </View>

              {formError ? (
                <Text style={[styles.errorText, { color: colors.error }]}>
                  {formError}
                </Text>
              ) : null}
            </View>

            <View style={styles.actions}>
              <Pressable
                accessibilityRole="button"
                onPress={handleAccountContinue}
                style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
              >
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  Save & continue
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(3)}
                style={[
                  styles.secondaryBtn,
                  { borderColor: colors.outlineVariant },
                ]}
              >
                <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
                  Skip for now
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setStep(1)}
                style={styles.textBtn}
              >
                <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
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
                Step 3 of 3 · Contacts
              </Text>
              <Text style={[styles.pageTitle, { color: colors.onSurface }]}>
                Bring in your contacts
              </Text>
              <Text style={[styles.bodyCopy, { color: colors.onSurfaceVariant }]}>
                Import contacts straight from your phone so you can mark trusted
                callers and keep your dialer familiar.
              </Text>
            </View>

            <View
              style={[
                styles.infoCard,
                {
                  backgroundColor: colors.surfaceLow,
                  borderColor: colors.outlineVariant,
                },
              ]}
            >
              <Text style={[styles.cardTitle, { color: colors.onSurface }]}>
                What can be imported
              </Text>
              <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                • Phone contacts (Android & iOS) — supported right now via native
                permission.
              </Text>
              <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                • Truecaller history / spam DB — not supported (Truecaller offers no
                public import API).
              </Text>
              <Text style={[styles.smallCopy, { color: colors.onSurfaceVariant }]}>
                • Google Phone call log — requires a standalone Android Default
                Phone build (not available in Expo Go or iOS).
              </Text>
            </View>

            {contactsStatus ? (
              <View
                style={[
                  styles.statusBox,
                  {
                    borderColor: colors.outlineVariant,
                    backgroundColor: colors.surfaceContainer,
                  },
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
                style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
              >
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  Allow contacts access
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={finish}
                style={[
                  styles.secondaryBtn,
                  { borderColor: colors.outlineVariant },
                ]}
              >
                <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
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
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.xl,
    justifyContent: 'space-between',
    gap: spacing.xl,
  },
  progressRow: {
    flexDirection: 'row',
    gap: spacing.sm,
  },
  progressBar: {
    flex: 1,
    height: 3,
    borderRadius: radius.full,
  },
  stepWrap: {
    flex: 1,
    justifyContent: 'space-between',
    gap: spacing.xl,
  },
  heroCard: {
    borderWidth: 1,
    borderRadius: radius.lg,
    padding: spacing.xl,
    gap: spacing.lg,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.md,
  },
  shieldBadge: {
    width: 40,
    height: 40,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
  },
  brandName: {
    ...typography.headlineSm,
  },
  heroTitle: {
    ...typography.display,
  },
  headerBlock: {
    gap: spacing.sm,
  },
  stepTag: {
    ...typography.labelMd,
  },
  pageTitle: {
    ...typography.headlineLg,
  },
  bodyCopy: {
    ...typography.bodyLg,
  },
  smallCopy: {
    ...typography.bodyMd,
  },
  waveBox: {
    paddingVertical: spacing.md,
    borderTopWidth: 1,
    borderBottomWidth: 1,
  },
  honestBox: {
    gap: spacing.xs,
  },
  formBlock: {
    gap: spacing.lg,
  },
  field: {
    gap: spacing.xs,
  },
  metaLabel: {
    ...typography.labelMd,
  },
  input: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.md,
    ...typography.bodyLg,
  },
  errorText: {
    ...typography.bodyMd,
  },
  infoCard: {
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.lg,
    gap: spacing.sm,
  },
  cardTitle: {
    ...typography.titleMd,
  },
  statusBox: {
    borderWidth: 1,
    borderRadius: radius.sm,
    padding: spacing.md,
  },
  actions: {
    gap: spacing.md,
  },
  primaryBtn: {
    width: '100%',
    paddingVertical: spacing.md + 2,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  primaryBtnText: {
    ...typography.labelLg,
  },
  secondaryBtn: {
    width: '100%',
    paddingVertical: spacing.md + 2,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
  },
  secondaryBtnText: {
    ...typography.labelLg,
  },
  textBtn: {
    alignItems: 'center',
    paddingVertical: spacing.xs,
  },
});
