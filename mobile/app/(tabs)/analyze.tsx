/**
 * app/(tabs)/analyze.tsx — Analyze screen matching Stitch Analyze.html.
 *
 * Picks an audio clip, optionally accepts a caller transcript for fused
 * acoustic + context analysis via POST /analyze, and presents the editorial
 * threat meter, evidence chips, and OTP challenge trigger.
 */

import * as DocumentPicker from 'expo-document-picker';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader } from '@/components/EditorialChrome';
import { colors, radius, spacing, typography } from '@/constants/Colors';
import {
  ApiError,
  detectAudio,
  sendCallerOtp,
  tierLabel,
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
  if (result.risk_level === 'high') return 'INTERVENE';
  if (result.risk_level === 'suspicious' || result.risk_level === 'uncertain') {
    return 'CHALLENGE';
  }
  return 'MONITOR';
}

function tierColor(tier: InterventionTier): string {
  if (tier === 'INTERVENE') return colors.tertiary;
  if (tier === 'CHALLENGE') return colors.secondary;
  return colors.primary;
}

export default function AnalyzeScreen() {
  const [selectedFile, setSelectedFile] = useState<SelectedFile | null>(null);
  const [transcript, setTranscript] = useState('');
  const [callerPhone, setCallerPhone] = useState('');
  const [showOtpInput, setShowOtpInput] = useState(false);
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
      if (ext === 'm4a' || ext === 'aac' || ext === 'webm') {
        setError(
          `.${ext.toUpperCase()} is not decoded natively on the server yet. Select WAV, FLAC, OGG, Opus, or MP3.`,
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
      const res = await detectAudio(
        selectedFile.uri,
        selectedFile.name,
        selectedFile.mimeType,
        transcript,
      );
      setResult(res);
    } catch (err: any) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError(err?.message || 'Could not reach the Hahlou backend.');
      }
    } finally {
      setLoading(false);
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
      Alert.alert('Phone required', 'Enter the caller number to send a verification OTP.');
      return;
    }
    setOtpSending(true);
    setOtpMessage(null);
    try {
      await sendCallerOtp(phone);
      setOtpMessage(
        'Demo OTP request recorded on backend. SMS delivery is mocked in v1.',
      );
    } catch (err: any) {
      setOtpMessage(
        err instanceof ApiError
          ? err.detail
          : 'Could not reach OTP endpoint.',
      );
    } finally {
      setOtpSending(false);
    }
  };

  const scorePct = result
    ? Math.round(
        result.fused_assessment?.overall_risk_pct ?? result.probability * 100,
      )
    : null;
  const tier = result ? deriveTier(result) : 'MONITOR';
  const accent = tierColor(tier);
  const evidenceChips = result
    ? (result.fused_assessment?.evidence_chips?.length
        ? result.fused_assessment.evidence_chips
        : [
            result.is_ai ? 'Synthetic harmonics' : 'Natural acoustics',
            result.model_loaded ? 'ONNX MobileNetV2' : 'Fallback mode',
          ])
    : [];

  return (
    <SafeAreaView style={styles.safeArea} edges={['top']}>
      <EditorialHeader />
      <ScrollView
        style={styles.scroll}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.topSection}>
          {/* Audio File Context Row */}
          <View style={styles.fileRow}>
            <Text style={styles.fileText} numberOfLines={1}>
              {selectedFile ? selectedFile.name : 'No audio file selected'}
            </Text>
            <Text style={styles.fileDuration}>
              {result ? formatDuration(result.duration_s) : '--:--'}
            </Text>
          </View>

          {/* Threat Score & Tier */}
          {result && scorePct !== null ? (
            <View style={styles.scoreSection}>
              <View style={styles.scoreHeader}>
                <Text style={styles.metaLabel}>Threat score (0–100)</Text>
                <Text style={[styles.metaLabel, { color: accent }]}>
                  {tierLabel(tier)}
                </Text>
              </View>

              <View style={styles.scoreValueRow}>
                <Text style={[styles.scoreNumber, { color: accent }]}>
                  {scorePct}
                </Text>
                <Text style={styles.scoreDenom}>/ 100</Text>
              </View>

              <View
                accessible
                accessibilityRole="progressbar"
                accessibilityValue={{ min: 0, max: 100, now: scorePct }}
                accessibilityLabel={`Threat score ${scorePct} out of 100`}
                style={styles.meterTrack}
              >
                <View
                  style={[
                    styles.meterFill,
                    {
                      width: `${Math.max(0, Math.min(100, scorePct))}%`,
                      backgroundColor: accent,
                    },
                  ]}
                />
              </View>

              <Text style={styles.summaryText}>
                {result.fused_assessment?.alert_message || result.risk_band}
              </Text>
            </View>
          ) : (
            <View style={styles.emptySection}>
              <Text style={styles.emptyHeadline}>Inspect a voice recording</Text>
              <Text style={styles.summaryText}>
                Upload a WAV, FLAC, OGG, Opus, or MP3 clip (minimum 0.5 s).
                Batch analysis scores the first 3.0 seconds of audio.
              </Text>
            </View>
          )}

          {/* Optional transcript context input */}
          <View style={styles.transcriptSection}>
            <Text style={styles.metaLabel}>Optional call transcript (context fusion)</Text>
            <TextInput
              value={transcript}
              onChangeText={setTranscript}
              placeholder="Paste words spoken by the caller to check scam cues"
              placeholderTextColor={colors.outline}
              multiline
              style={styles.textInput}
            />
          </View>

          {/* Explainable Evidence Chips */}
          {result ? (
            <View style={styles.evidenceSection}>
              <Text style={styles.metaLabel}>Explainable evidence</Text>
              <View style={styles.chipWrap}>
                {evidenceChips.map((chip) => (
                  <View key={chip} style={styles.chip}>
                    <Text style={styles.chipText}>{chip}</Text>
                  </View>
                ))}
              </View>
            </View>
          ) : null}

          {error ? (
            <View style={styles.errorBanner}>
              <Text style={styles.errorText}>{error}</Text>
            </View>
          ) : null}

          {showOtpInput && result ? (
            <View style={styles.otpSection}>
              <Text style={styles.metaLabel}>Caller phone number (mocked SMS in v1)</Text>
              <TextInput
                value={callerPhone}
                onChangeText={setCallerPhone}
                placeholder="+91 98204 11892"
                placeholderTextColor={colors.outline}
                keyboardType="phone-pad"
                style={styles.textInput}
              />
              {otpMessage ? (
                <Text style={styles.otpNote}>{otpMessage}</Text>
              ) : null}
            </View>
          ) : null}
        </View>

        {/* Actions */}
        <View style={styles.actions}>
          {result ? (
            <Pressable
              accessibilityRole="button"
              disabled={otpSending}
              onPress={handleOtpChallenge}
              style={[styles.primaryBtn, otpSending && styles.btnDisabled]}
            >
              {otpSending ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <Text style={styles.primaryBtnText}>
                  {showOtpInput ? 'Send OTP challenge' : 'Verify caller via OTP'}
                </Text>
              )}
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              disabled={loading}
              onPress={runAnalysis}
              style={[styles.primaryBtn, loading && styles.btnDisabled]}
            >
              {loading ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <Text style={styles.primaryBtnText}>
                  {selectedFile ? 'Analyze selected file' : 'Select audio file'}
                </Text>
              )}
            </Pressable>
          )}

          <Pressable
            accessibilityRole="button"
            disabled={loading}
            onPress={pickFile}
            style={styles.secondaryBtn}
          >
            <Text style={styles.secondaryBtnText}>
              {selectedFile ? 'Select another audio file' : 'Browse device files'}
            </Text>
          </Pressable>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: colors.background,
  },
  scroll: {
    flex: 1,
  },
  content: {
    flexGrow: 1,
    justifyContent: 'space-between',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.xxl,
    gap: spacing.xl,
  },
  topSection: {
    gap: spacing.xl,
  },
  fileRow: {
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.outlineVariant,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  fileText: {
    ...typography.monoSm,
    color: colors.onSurfaceVariant,
    flex: 1,
  },
  fileDuration: {
    ...typography.monoSm,
    color: colors.onSurfaceVariant,
    fontVariant: ['tabular-nums'],
  },
  scoreSection: {
    gap: spacing.md,
  },
  scoreHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'baseline',
  },
  metaLabel: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  scoreValueRow: {
    flexDirection: 'row',
    alignItems: 'baseline',
    gap: spacing.sm,
  },
  scoreNumber: {
    ...typography.monoLg,
    fontVariant: ['tabular-nums'],
  },
  scoreDenom: {
    ...typography.monoMd,
    color: colors.onSurfaceVariant,
    fontVariant: ['tabular-nums'],
  },
  meterTrack: {
    width: '100%',
    height: 2,
    backgroundColor: colors.outlineVariant,
  },
  meterFill: {
    height: 2,
  },
  emptySection: {
    gap: spacing.sm,
  },
  emptyHeadline: {
    ...typography.headlineLg,
    color: colors.onSurface,
  },
  summaryText: {
    ...typography.bodyLg,
    color: colors.onSurfaceVariant,
  },
  transcriptSection: {
    paddingTop: spacing.lg,
    borderTopWidth: 1,
    borderTopColor: colors.outlineVariant,
    gap: spacing.sm,
  },
  textInput: {
    borderWidth: 1,
    borderColor: colors.outlineVariant,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    color: colors.onSurface,
    backgroundColor: colors.surfaceLowest,
    ...typography.bodyMd,
  },
  evidenceSection: {
    paddingTop: spacing.lg,
    borderTopWidth: 1,
    borderTopColor: colors.outlineVariant,
    gap: spacing.md,
  },
  chipWrap: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: spacing.sm,
  },
  chip: {
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.outlineVariant,
  },
  chipText: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  errorBanner: {
    paddingVertical: spacing.md,
    borderTopWidth: 1,
    borderBottomWidth: 1,
    borderColor: colors.error,
  },
  errorText: {
    ...typography.bodyMd,
    color: colors.error,
  },
  otpSection: {
    paddingTop: spacing.lg,
    borderTopWidth: 1,
    borderTopColor: colors.outlineVariant,
    gap: spacing.sm,
  },
  otpNote: {
    ...typography.labelMd,
    color: colors.secondary,
  },
  actions: {
    paddingTop: spacing.lg,
    borderTopWidth: 1,
    borderTopColor: colors.outlineVariant,
    gap: spacing.md,
  },
  primaryBtn: {
    width: '100%',
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.sm,
    backgroundColor: colors.primary,
    alignItems: 'center',
  },
  primaryBtnText: {
    ...typography.labelLg,
    color: colors.onPrimary,
  },
  secondaryBtn: {
    width: '100%',
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.outlineVariant,
    alignItems: 'center',
  },
  secondaryBtnText: {
    ...typography.labelLg,
    color: colors.onSurface,
  },
  btnDisabled: {
    opacity: 0.6,
  },
});
