/**
 * app/(tabs)/analyze.tsx — Check tab (Pixel Blue · Borderless Tonal).
 *
 * Calm, plain-language audio clip check with prominent red alert action
 * when AI-generated speech is detected.
 */

import * as DocumentPicker from 'expo-document-picker';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Linking,
  Platform,
  Pressable,
  ScrollView,
  Share,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import Svg, { Circle, Path } from 'react-native-svg';

import { normalizePhoneE164, useApp } from '@/context/AppContext';
import {
  ApiError,
  detectAudio,
  requestOtpV2,
  sendCallerOtp,
  verifyCallerChallengeOtpV2,
  type DetectionResult,
  type InterventionTier,
} from '@/services/api';

interface SelectedFile {
  uri: string;
  name: string;
  mimeType: string;
}

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function deriveTier(result: DetectionResult): InterventionTier {
  if (result.fused_assessment?.intervention_tier) {
    return result.fused_assessment.intervention_tier;
  }
  if (result.is_ai || result.risk_level === 'high') return 'INTERVENE';
  if (result.risk_level === 'suspicious' || result.risk_level === 'uncertain') {
    return 'CHALLENGE';
  }
  return 'MONITOR';
}

function plainVerdict(tier: InterventionTier, isAi: boolean): string {
  if (tier === 'INTERVENE' || isAi) return 'Likely AI-generated';
  if (tier === 'CHALLENGE') return 'Use caution';
  return 'Likely real voice';
}

function isTechnicalChip(chip: string): boolean {
  return /onnx|mobilenet|fallback|model_loaded|softmax|logit/i.test(chip);
}

function AudioFileIcon({ color }: { color: string }) {
  return (
    <Svg width={20} height={20} viewBox="0 0 24 24" fill="none">
      <Path
        d="M9 18V6l11-2v12"
        stroke={color}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Circle cx={6} cy={18} r={3} stroke={color} strokeWidth={1.8} />
      <Circle cx={17} cy={16} r={3} stroke={color} strokeWidth={1.8} />
    </Svg>
  );
}

function AlertIcon({ color }: { color: string }) {
  return (
    <Svg width={20} height={20} viewBox="0 0 24 24" fill="none">
      <Path
        d="M12 3L2.5 20h19L12 3z"
        stroke={color}
        strokeWidth={2}
        strokeLinejoin="round"
      />
      <Path
        d="M12 9.5v4.5M12 17h.01"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
      />
    </Svg>
  );
}

function CheckCircleIcon({ color }: { color: string }) {
  return (
    <Svg width={20} height={20} viewBox="0 0 24 24" fill="none">
      <Circle cx={12} cy={12} r={9} stroke={color} strokeWidth={1.8} />
      <Path
        d="M8.5 12.2l2.3 2.3 4.7-4.8"
        stroke={color}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

export default function AnalyzeScreen() {
  const {
    colors,
    resolvedTheme,
    isTrustedPhone,
    trustedPhones,
    isAuthenticatedV2,
    detectionLanguage,
  } = useApp();
  const isDark = resolvedTheme === 'dark';

  const callGreen = colors.callGreen ?? (isDark ? '#6DD58C' : '#146C2E');
  const safeSoftBg = isDark ? '#142B1E' : '#E6F4EA';
  const dangerSoftBg = colors.dangerContainer ?? (isDark ? '#411818' : '#FCE8E6');
  const warnSoftBg = colors.warnContainer ?? (isDark ? '#3A2E14' : '#FEF7E0');

  const [selectedFile, setSelectedFile] = useState<SelectedFile | null>(null);
  const [transcript, setTranscript] = useState('');
  const [callerPhone, setCallerPhone] = useState('');
  const [showOtpInput, setShowOtpInput] = useState(false);
  const [otpChallengeId, setOtpChallengeId] = useState<string | null>(null);
  const [otpCode, setOtpCode] = useState('');
  const [otpSending, setOtpSending] = useState(false);
  const [otpMessage, setOtpMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<DetectionResult | null>(null);

  const pickFile = async () => {
    try {
      setError(null);
      setOtpMessage(null);
      const picked = await DocumentPicker.getDocumentAsync({
        type: ['audio/*'],
        copyToCacheDirectory: true,
      });
      if (picked.canceled || !picked.assets?.[0]) {
        return;
      }
      const asset = picked.assets[0];
      const name = asset.name || 'audio.wav';
      const ext = name.split('.').pop()?.toLowerCase() ?? '';
      if (ext === 'm4a' || ext === 'aac' || ext === 'webm' || ext === 'weba') {
        setError(
          `.${ext.toUpperCase()} files are not supported yet. Please pick a WAV, FLAC, OGG, Opus, or MP3 voice note.`,
        );
        return;
      }
      setSelectedFile({
        uri: asset.uri,
        name,
        mimeType: asset.mimeType || 'audio/wav',
      });
      setResult(null);
    } catch (err: any) {
      setError(err?.message || 'Could not select audio file.');
    }
  };

  const runAnalysis = async () => {
    if (!selectedFile) {
      await pickFile();
      return;
    }
    setLoading(true);
    setError(null);
    setOtpMessage(null);
    try {
      const cleanCaller = callerPhone.trim();
      const res = await detectAudio(
        selectedFile.uri,
        selectedFile.name,
        selectedFile.mimeType,
        transcript,
        true,
        {
          language: detectionLanguage,
          ...(cleanCaller
            ? {
                callerPhone: cleanCaller,
                callerIsTrusted: isTrustedPhone(cleanCaller),
              }
            : {}),
        },
      );
      setResult(res);
    } catch (err: any) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError(err?.message || 'Could not reach the Hahlou server right now.');
      }
    } finally {
      setLoading(false);
    }
  };

  const handleShareWarning = async () => {
    const scoreText = scorePct !== null ? `${scorePct}/100 risk` : 'suspected AI voice';
    const msg = `Hahlou warning: Voice note "${selectedFile?.name || 'clip'}" scored ${scoreText}. Do not share OTPs or send money without direct verification.`;
    try {
      await Share.share({ message: msg });
    } catch {
      setOtpMessage(msg);
    }
  };

  const handleWarnContact = () => {
    const scoreText = scorePct !== null ? `${scorePct}/100 risk` : 'suspected AI voice';
    const warningMsg = `Hahlou warning: I checked a suspicious voice note (${scoreText}). Please verify before acting on any urgent request.`;
    const primaryTrusted = trustedPhones[0];
    if (Platform.OS === 'web') {
      Share.share({ message: warningMsg }).catch(() => {
        setOtpMessage(warningMsg);
      });
      return;
    }
    if (primaryTrusted) {
      Alert.alert(
        'Warn trusted contact',
        `Contact ${primaryTrusted} or share this warning.`,
        [
          { text: 'Cancel', style: 'cancel' },
          {
            text: `Call ${primaryTrusted}`,
            onPress: () => Linking.openURL(`tel:${primaryTrusted}`).catch(() => {}),
          },
          {
            text: 'Send SMS',
            onPress: () =>
              Linking.openURL(`sms:${primaryTrusted}?body=${encodeURIComponent(warningMsg)}`).catch(() => {}),
          },
        ],
      );
    } else {
      Share.share({ message: warningMsg }).catch(() => {});
    }
  };

  const handleOtpChallenge = async () => {
    if (!showOtpInput) {
      setShowOtpInput(true);
      setOtpMessage(null);
      return;
    }
    const phone = callerPhone.trim();
    if (!phone) {
      Alert.alert('Phone required', 'Enter the caller number to send a quick verification check.');
      return;
    }
    setOtpSending(true);
    setOtpMessage(null);
    try {
      const phoneE164 = normalizePhoneE164(phone);
      if (isAuthenticatedV2 && phoneE164) {
        const res = await requestOtpV2(phoneE164, 'caller_challenge');
        setOtpChallengeId(res.challenge_id);
        setOtpMessage(`Verification challenge sent to ${phoneE164} (${res.delivery_status}).`);
      } else {
        await sendCallerOtp(phone);
        setOtpMessage('Verification check logged on your server (demo SMS mode).');
      }
    } catch (err: any) {
      setOtpMessage(err instanceof ApiError ? err.detail : 'Could not send check right now.');
    } finally {
      setOtpSending(false);
    }
  };

  const handleVerifyChallengeOtp = async () => {
    const phoneE164 = normalizePhoneE164(callerPhone.trim());
    if (!phoneE164 || otpCode.trim().length < 4) {
      setOtpMessage('Enter the caller phone and verification code first.');
      return;
    }
    setOtpSending(true);
    try {
      await verifyCallerChallengeOtpV2({
        challengeId: otpChallengeId ?? undefined,
        phoneE164,
        code: otpCode.trim(),
      });
      setOtpChallengeId(null);
      setOtpCode('');
      setOtpMessage('Caller verification confirmed.');
    } catch (err: any) {
      setOtpMessage(err instanceof ApiError ? err.detail : 'Invalid or expired code.');
    } finally {
      setOtpSending(false);
    }
  };

  const scorePct = result
    ? Math.round(result.fused_assessment?.overall_risk_pct ?? result.probability * 100)
    : null;
  const tier = result ? deriveTier(result) : 'MONITOR';
  const isFlaggedAi = Boolean(result && (tier === 'INTERVENE' || result.is_ai));

  const accent = isFlaggedAi
    ? colors.error
    : tier === 'CHALLENGE'
      ? colors.secondary
      : callGreen;

  const verdictBg = isFlaggedAi
    ? dangerSoftBg
    : tier === 'CHALLENGE'
      ? warnSoftBg
      : safeSoftBg;

  const rawChips = result?.fused_assessment?.evidence_chips ?? [];
  const evidenceChips = result
    ? rawChips.filter((c) => !isTechnicalChip(c)).length > 0
      ? rawChips.filter((c) => !isTechnicalChip(c))
      : [
          isFlaggedAi
            ? 'Unnatural speech patterns'
            : tier === 'CHALLENGE'
              ? 'Mixed voice signals'
              : 'Consistent natural tone',
        ]
    : [];

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        {/* Calm Header */}
        <View style={styles.header}>
          <Text style={[styles.title, { color: colors.onSurface }]}>
            Check voice note
          </Text>
          <Text style={[styles.subtitle, { color: colors.onSurfaceVariant }]}>
            Upload a clip to see if it sounds real or AI-generated.
          </Text>
        </View>

        {/* Main Borderless Tonal Card */}
        <View style={[styles.mainCard, { backgroundColor: colors.surfaceLow }]}>
          <View
            style={[
              styles.filePill,
              { backgroundColor: colors.surfaceContainer },
            ]}
          >
            <AudioFileIcon color={selectedFile ? colors.primary : colors.onSurfaceVariant} />
            <Text
              style={[
                styles.fileName,
                {
                  color: selectedFile ? colors.onSurface : colors.onSurfaceVariant,
                },
              ]}
              numberOfLines={1}
            >
              {selectedFile ? selectedFile.name : 'No audio file selected'}
            </Text>
            <Text style={[styles.fileDuration, { color: colors.onSurfaceVariant }]}>
              {result ? formatDuration(result.duration_s) : '--:--'}
            </Text>
          </View>

          {result && scorePct !== null ? (
            <View style={styles.resultBlock} accessibilityLiveRegion="polite">
              <View style={[styles.verdictBanner, { backgroundColor: verdictBg }]}>
                {isFlaggedAi ? (
                  <AlertIcon color={accent} />
                ) : tier === 'CHALLENGE' ? (
                  <AlertIcon color={accent} />
                ) : (
                  <CheckCircleIcon color={accent} />
                )}
                <Text style={[styles.verdictText, { color: accent }]}>
                  {plainVerdict(tier, result.is_ai)}
                </Text>
              </View>

              <View style={styles.scoreRow}>
                <Text style={[styles.scoreNumber, { color: colors.onSurface }]}>
                  {scorePct}
                </Text>
                <Text style={[styles.scoreDenom, { color: colors.onSurfaceVariant }]}>
                  / 100 risk score
                </Text>
              </View>

              <View
                style={[
                  styles.progressTrack,
                  { backgroundColor: colors.surfaceContainer },
                ]}
              >
                <View
                  style={[
                    styles.progressFill,
                    {
                      width: `${Math.max(4, Math.min(100, scorePct))}%`,
                      backgroundColor: accent,
                    },
                  ]}
                />
              </View>

              <Text style={[styles.summaryText, { color: colors.onSurfaceVariant }]}>
                {isFlaggedAi
                  ? 'Strong signs of a synthetic voice were found. Pause before trusting this request.'
                  : tier === 'CHALLENGE'
                    ? 'Some signals look unusual. Verify the caller on a known number.'
                    : result.fused_assessment?.alert_message ||
                      'The audio sounds consistent with a natural human voice.'}
              </Text>

              <View style={styles.chipWrap}>
                {evidenceChips.map((chip) => (
                  <View
                    key={chip}
                    style={[
                      styles.chip,
                      { backgroundColor: colors.surfaceContainer },
                    ]}
                  >
                    <Text style={[styles.chipText, { color: colors.onSurfaceVariant }]}>
                      {chip}
                    </Text>
                  </View>
                ))}
              </View>
            </View>
          ) : (
            <View style={styles.emptyBlock}>
              <Text style={[styles.emptyTitle, { color: colors.onSurface }]}>
                Select a recording to check
              </Text>
              <Text style={[styles.summaryText, { color: colors.onSurfaceVariant }]}>
                Supports WAV, FLAC, OGG, Opus, and MP3 files (at least 0.5 seconds long).
              </Text>
            </View>
          )}
        </View>

        {/* Prominent Red Alert Action when AI-generated */}
        {isFlaggedAi ? (
          <View style={styles.alertActions}>
            <Pressable
              accessibilityRole="button"
              onPress={handleShareWarning}
              style={({ pressed }) => [
                styles.redAlertBtn,
                { backgroundColor: colors.error, opacity: pressed ? 0.88 : 1 },
              ]}
            >
              <AlertIcon color={colors.onError} />
              <Text style={[styles.redAlertBtnText, { color: colors.onError }]}>
                AI voice detected — Share scam alert
              </Text>
            </Pressable>

            <Pressable
              accessibilityRole="button"
              onPress={handleWarnContact}
              style={({ pressed }) => [
                styles.warnSoftBtn,
                { backgroundColor: dangerSoftBg, opacity: pressed ? 0.85 : 1 },
              ]}
            >
              <Text style={[styles.warnSoftBtnText, { color: colors.error }]}>
                Warn trusted contact
              </Text>
            </Pressable>
          </View>
        ) : null}

        {/* Optional Phrase Input */}
        <View style={[styles.optionalCard, { backgroundColor: colors.surfaceLow }]}>
          <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>
            Optional phrase from caller
          </Text>
          <Text style={[styles.fieldHint, { color: colors.onSurfaceVariant }]}>
            Add what they asked for (like an OTP or urgent transfer) to improve the check.
          </Text>
          <TextInput
            value={transcript}
            onChangeText={setTranscript}
            placeholder="e.g., Send the 6-digit code right away"
            placeholderTextColor={colors.onSurfaceVariant}
            multiline
            style={[
              styles.tonalInput,
              {
                color: colors.onSurface,
                backgroundColor: colors.surfaceContainer,
              },
            ]}
          />
          {result && selectedFile ? (
            <Pressable
              accessibilityRole="button"
              disabled={loading}
              onPress={runAnalysis}
              style={({ pressed }) => [
                styles.chip,
                {
                  alignSelf: 'flex-start',
                  backgroundColor: colors.primaryContainer,
                  opacity: loading ? 0.6 : pressed ? 0.85 : 1,
                },
              ]}
            >
              <Text style={[styles.chipText, { color: colors.primary }]}>
                {loading ? 'Re-checking…' : 'Re-check with phrase'}
              </Text>
            </Pressable>
          ) : null}
        </View>

        {error ? (
          <View style={[styles.errorCard, { backgroundColor: dangerSoftBg }]}>
            <Text style={[styles.errorText, { color: colors.error }]}>
              {error}
            </Text>
          </View>
        ) : null}

        {/* Primary Pill CTAs */}
        <View style={styles.actions}>
          <Pressable
            accessibilityRole="button"
            disabled={loading}
            onPress={result ? pickFile : selectedFile ? runAnalysis : pickFile}
            style={({ pressed }) => [
              styles.primaryPill,
              {
                backgroundColor: colors.primary,
                opacity: loading ? 0.65 : pressed ? 0.88 : 1,
              },
            ]}
          >
            {loading ? (
              <ActivityIndicator color={colors.onPrimary} />
            ) : (
              <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                {result
                  ? 'Check another file'
                  : selectedFile
                    ? 'Check selected file'
                    : 'Pick audio file'}
              </Text>
            )}
          </Pressable>

          {selectedFile && !result ? (
            <Pressable
              accessibilityRole="button"
              disabled={loading}
              onPress={pickFile}
              style={({ pressed }) => [
                styles.secondaryPill,
                {
                  backgroundColor: colors.surfaceContainer,
                  opacity: pressed ? 0.85 : 1,
                },
              ]}
            >
              <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
                Choose a different file
              </Text>
            </Pressable>
          ) : null}
        </View>

        {/* Quiet Optional OTP Check */}
        {result ? (
          <View style={[styles.quietOtpCard, { backgroundColor: colors.surfaceLow }]}>
            <Pressable
              accessibilityRole="button"
              disabled={otpSending}
              onPress={handleOtpChallenge}
              style={styles.quietOtpHeader}
            >
              <View style={{ flex: 1, gap: 2 }}>
                <Text style={[styles.quietOtpTitle, { color: colors.onSurface }]}>
                  Secondary OTP check
                </Text>
                <Text style={[styles.fieldHint, { color: colors.onSurfaceVariant }]}>
                  Optional demo check to confirm a caller&apos;s number
                </Text>
              </View>
              {otpSending ? (
                <ActivityIndicator color={colors.primary} size="small" />
              ) : (
                <Text style={[styles.quietOtpAction, { color: colors.primary }]}>
                  {showOtpInput ? 'Send' : 'Open'}
                </Text>
              )}
            </Pressable>

            {showOtpInput ? (
              <>
                <TextInput
                  value={callerPhone}
                  onChangeText={setCallerPhone}
                  placeholder="+91 98204 11892"
                  placeholderTextColor={colors.onSurfaceVariant}
                  keyboardType="phone-pad"
                  style={[
                    styles.tonalInput,
                    {
                      color: colors.onSurface,
                      backgroundColor: colors.surfaceContainer,
                    },
                  ]}
                />
                {otpChallengeId ? (
                  <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}>
                    <TextInput
                      value={otpCode}
                      onChangeText={setOtpCode}
                      placeholder="6-digit code"
                      placeholderTextColor={colors.onSurfaceVariant}
                      keyboardType="number-pad"
                      style={[
                        styles.tonalInput,
                        {
                          flex: 1,
                          color: colors.onSurface,
                          backgroundColor: colors.surfaceContainer,
                        },
                      ]}
                    />
                    <Pressable
                      accessibilityRole="button"
                      disabled={otpSending}
                      onPress={handleVerifyChallengeOtp}
                      style={[styles.chip, { backgroundColor: colors.primaryContainer }]}
                    >
                      <Text style={[styles.chipText, { color: colors.primary }]}>
                        Verify
                      </Text>
                    </Pressable>
                  </View>
                ) : null}
              </>
            ) : null}

            {otpMessage ? (
              <Text style={[styles.fieldHint, { color: colors.primary }]}>
                {otpMessage}
              </Text>
            ) : null}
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
  content: {
    paddingHorizontal: 20,
    paddingTop: 18,
    paddingBottom: 40,
    gap: 16,
  },
  header: {
    gap: 4,
    marginBottom: 4,
  },
  title: {
    fontSize: 28,
    fontWeight: '600',
    letterSpacing: -0.5,
  },
  subtitle: {
    fontSize: 15,
    lineHeight: 21,
  },
  mainCard: {
    borderRadius: 20,
    padding: 18,
    gap: 16,
  },
  filePill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    borderRadius: 9999,
    paddingHorizontal: 14,
    paddingVertical: 10,
  },
  fileName: {
    flex: 1,
    fontSize: 14,
    fontWeight: '500',
  },
  fileDuration: {
    fontSize: 13,
    fontWeight: '500',
    fontVariant: ['tabular-nums'],
  },
  emptyBlock: {
    gap: 6,
    paddingVertical: 12,
  },
  emptyTitle: {
    fontSize: 18,
    fontWeight: '600',
  },
  resultBlock: {
    gap: 12,
  },
  verdictBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    alignSelf: 'flex-start',
    borderRadius: 9999,
    paddingHorizontal: 14,
    paddingVertical: 8,
  },
  verdictText: {
    fontSize: 15,
    fontWeight: '600',
  },
  scoreRow: {
    flexDirection: 'row',
    alignItems: 'baseline',
    gap: 6,
  },
  scoreNumber: {
    fontSize: 38,
    fontWeight: '600',
    letterSpacing: -1,
    fontVariant: ['tabular-nums'],
  },
  scoreDenom: {
    fontSize: 15,
    fontWeight: '500',
    fontVariant: ['tabular-nums'],
  },
  progressTrack: {
    height: 10,
    width: '100%',
    borderRadius: 9999,
    overflow: 'hidden',
  },
  progressFill: {
    height: 10,
    borderRadius: 9999,
  },
  summaryText: {
    fontSize: 14,
    lineHeight: 20,
  },
  chipWrap: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 2,
  },
  chip: {
    borderRadius: 9999,
    paddingHorizontal: 12,
    paddingVertical: 6,
  },
  chipText: {
    fontSize: 12,
    fontWeight: '500',
  },
  alertActions: {
    gap: 10,
  },
  redAlertBtn: {
    width: '100%',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
    borderRadius: 9999,
    paddingVertical: 16,
    paddingHorizontal: 20,
  },
  redAlertBtnText: {
    fontSize: 15,
    fontWeight: '700',
  },
  warnSoftBtn: {
    width: '100%',
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: 9999,
    paddingVertical: 13,
    paddingHorizontal: 20,
  },
  warnSoftBtnText: {
    fontSize: 14,
    fontWeight: '600',
  },
  optionalCard: {
    borderRadius: 20,
    padding: 18,
    gap: 8,
  },
  fieldLabel: {
    fontSize: 15,
    fontWeight: '600',
  },
  fieldHint: {
    fontSize: 13,
    lineHeight: 18,
  },
  tonalInput: {
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 15,
    lineHeight: 20,
    minHeight: 48,
  },
  errorCard: {
    borderRadius: 16,
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  errorText: {
    fontSize: 14,
    lineHeight: 20,
    fontWeight: '500',
  },
  actions: {
    gap: 10,
  },
  primaryPill: {
    width: '100%',
    borderRadius: 9999,
    paddingVertical: 15,
    alignItems: 'center',
    justifyContent: 'center',
  },
  primaryPillText: {
    fontSize: 15,
    fontWeight: '600',
  },
  secondaryPill: {
    width: '100%',
    borderRadius: 9999,
    paddingVertical: 14,
    alignItems: 'center',
    justifyContent: 'center',
  },
  secondaryPillText: {
    fontSize: 14,
    fontWeight: '600',
  },
  quietOtpCard: {
    borderRadius: 20,
    padding: 16,
    gap: 10,
  },
  quietOtpHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  quietOtpTitle: {
    fontSize: 14,
    fontWeight: '600',
  },
  quietOtpAction: {
    fontSize: 14,
    fontWeight: '600',
    paddingHorizontal: 8,
    paddingVertical: 4,
  },
});
