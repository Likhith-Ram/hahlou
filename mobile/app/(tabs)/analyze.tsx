/**
 * app/(tabs)/analyze.tsx — Linear theme-aware audio clip analyzer.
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
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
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

export default function AnalyzeScreen() {
  const { colors } = useApp();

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
      setOtpMessage('Demo OTP request recorded on backend. SMS delivery is mocked in v1.');
    } catch (err: any) {
      setOtpMessage(err instanceof ApiError ? err.detail : 'Could not reach OTP endpoint.');
    } finally {
      setOtpSending(false);
    }
  };

  const scorePct = result
    ? Math.round(result.fused_assessment?.overall_risk_pct ?? result.probability * 100)
    : null;
  const tier = result ? deriveTier(result) : 'MONITOR';
  const accent =
    tier === 'INTERVENE'
      ? colors.tertiary
      : tier === 'CHALLENGE'
        ? colors.secondary
        : colors.primary;
  const evidenceChips = result
    ? result.fused_assessment?.evidence_chips?.length
      ? result.fused_assessment.evidence_chips
      : [
          result.is_ai ? 'Synthetic harmonics' : 'Natural acoustics',
          result.model_loaded ? 'ONNX MobileNetV2' : 'Fallback mode',
        ]
    : [];

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <EditorialHeader title="Analyze" rightText="VOICE & CONTEXT" />
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.topSection}>
          <View
            style={[
              styles.fileRow,
              { borderBottomColor: colors.outlineVariant },
            ]}
          >
            <Text
              style={[styles.fileText, { color: colors.onSurfaceVariant }]}
              numberOfLines={1}
            >
              {selectedFile ? selectedFile.name : 'No audio file selected'}
            </Text>
            <Text style={[styles.fileDuration, { color: colors.onSurfaceVariant }]}>
              {result ? formatDuration(result.duration_s) : '--:--'}
            </Text>
          </View>

          {result && scorePct !== null ? (
            <View style={styles.scoreSection}>
              <View style={styles.scoreHeader}>
                <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                  Threat score (0–100)
                </Text>
                <Text style={[styles.metaLabel, { color: accent }]}>
                  {tierLabel(tier)}
                </Text>
              </View>

              <View style={styles.scoreValueRow}>
                <Text style={[styles.scoreNumber, { color: accent }]}>
                  {scorePct}
                </Text>
                <Text style={[styles.scoreDenom, { color: colors.onSurfaceVariant }]}>
                  / 100
                </Text>
              </View>

              <View
                style={[styles.meterTrack, { backgroundColor: colors.outlineVariant }]}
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

              <Text style={[styles.summaryText, { color: colors.onSurfaceVariant }]}>
                {result.fused_assessment?.alert_message || result.risk_band}
              </Text>
            </View>
          ) : (
            <View style={styles.emptySection}>
              <Text style={[styles.emptyHeadline, { color: colors.onSurface }]}>
                Inspect a voice recording
              </Text>
              <Text style={[styles.summaryText, { color: colors.onSurfaceVariant }]}>
                Select a WAV, FLAC, OGG, Opus, or MP3 clip (minimum 0.5 s) for
                deepfake and scam-context scoring.
              </Text>
            </View>
          )}

          <View
            style={[
              styles.transcriptSection,
              { borderTopColor: colors.outlineVariant },
            ]}
          >
            <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
              Optional call transcript (context fusion)
            </Text>
            <TextInput
              value={transcript}
              onChangeText={setTranscript}
              placeholder="Paste words spoken by the caller to check scam cues"
              placeholderTextColor={colors.outline}
              multiline
              style={[
                styles.textInput,
                {
                  color: colors.onSurface,
                  borderColor: colors.outlineVariant,
                  backgroundColor: colors.surfaceLowest,
                },
              ]}
            />
          </View>

          {result ? (
            <View
              style={[
                styles.evidenceSection,
                { borderTopColor: colors.outlineVariant },
              ]}
            >
              <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                Explainable evidence
              </Text>
              <View style={styles.chipWrap}>
                {evidenceChips.map((chip) => (
                  <View
                    key={chip}
                    style={[styles.chip, { borderColor: colors.outlineVariant }]}
                  >
                    <Text style={[styles.chipText, { color: colors.onSurface }]}>
                      {chip}
                    </Text>
                  </View>
                ))}
              </View>
            </View>
          ) : null}

          {error ? (
            <View style={[styles.errorBanner, { borderColor: colors.error }]}>
              <Text style={[styles.errorText, { color: colors.error }]}>
                {error}
              </Text>
            </View>
          ) : null}

          {showOtpInput && result ? (
            <View
              style={[
                styles.otpSection,
                { borderTopColor: colors.outlineVariant },
              ]}
            >
              <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                Caller phone number (mocked SMS in v1)
              </Text>
              <TextInput
                value={callerPhone}
                onChangeText={setCallerPhone}
                placeholder="+91 98204 11892"
                placeholderTextColor={colors.outline}
                keyboardType="phone-pad"
                style={[
                  styles.textInput,
                  {
                    color: colors.onSurface,
                    borderColor: colors.outlineVariant,
                    backgroundColor: colors.surfaceLowest,
                  },
                ]}
              />
              {otpMessage ? (
                <Text style={[styles.otpNote, { color: colors.secondary }]}>
                  {otpMessage}
                </Text>
              ) : null}
            </View>
          ) : null}
        </View>

        <View
          style={[
            styles.actions,
            { borderTopColor: colors.outlineVariant },
          ]}
        >
          {result ? (
            <Pressable
              accessibilityRole="button"
              disabled={otpSending}
              onPress={handleOtpChallenge}
              style={[
                styles.primaryBtn,
                { backgroundColor: colors.primary },
                otpSending && styles.btnDisabled,
              ]}
            >
              {otpSending ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  {showOtpInput ? 'Send OTP challenge' : 'Verify caller via OTP'}
                </Text>
              )}
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              disabled={loading}
              onPress={runAnalysis}
              style={[
                styles.primaryBtn,
                { backgroundColor: colors.primary },
                loading && styles.btnDisabled,
              ]}
            >
              {loading ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  {selectedFile ? 'Analyze selected file' : 'Select audio file'}
                </Text>
              )}
            </Pressable>
          )}

          <Pressable
            accessibilityRole="button"
            disabled={loading}
            onPress={pickFile}
            style={[
              styles.secondaryBtn,
              { borderColor: colors.outlineVariant },
            ]}
          >
            <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
              {selectedFile ? 'Select another audio file' : 'Browse device files'}
            </Text>
          </Pressable>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: { flex: 1 },
  content: {
    flexGrow: 1,
    justifyContent: 'space-between',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.xl,
    gap: spacing.xl,
  },
  topSection: { gap: spacing.lg },
  fileRow: {
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  fileText: { ...typography.monoSm, flex: 1 },
  fileDuration: { ...typography.monoSm, fontVariant: ['tabular-nums'] },
  scoreSection: { gap: spacing.sm },
  scoreHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline' },
  metaLabel: { ...typography.labelMd },
  scoreValueRow: { flexDirection: 'row', alignItems: 'baseline', gap: spacing.sm },
  scoreNumber: { ...typography.monoLg, fontVariant: ['tabular-nums'] },
  scoreDenom: { ...typography.monoMd, fontVariant: ['tabular-nums'] },
  meterTrack: { width: '100%', height: 3 },
  meterFill: { height: 3 },
  emptySection: { gap: spacing.sm },
  emptyHeadline: { ...typography.headlineLg },
  summaryText: { ...typography.bodyLg },
  transcriptSection: { paddingTop: spacing.lg, borderTopWidth: 1, gap: spacing.sm },
  textInput: { borderWidth: 1, borderRadius: radius.sm, paddingHorizontal: spacing.md, paddingVertical: spacing.sm, ...typography.bodyMd },
  evidenceSection: { paddingTop: spacing.lg, borderTopWidth: 1, gap: spacing.sm },
  chipWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
  chip: { paddingHorizontal: spacing.md, paddingVertical: spacing.xs, borderRadius: radius.sm, borderWidth: 1 },
  chipText: { ...typography.labelMd },
  errorBanner: { paddingVertical: spacing.sm, borderTopWidth: 1, borderBottomWidth: 1 },
  errorText: { ...typography.bodyMd },
  otpSection: { paddingTop: spacing.lg, borderTopWidth: 1, gap: spacing.sm },
  otpNote: { ...typography.labelMd },
  actions: { paddingTop: spacing.lg, borderTopWidth: 1, gap: spacing.md },
  primaryBtn: { width: '100%', paddingVertical: spacing.md, borderRadius: radius.sm, alignItems: 'center' },
  primaryBtnText: { ...typography.labelLg },
  secondaryBtn: { width: '100%', paddingVertical: spacing.md, borderRadius: radius.sm, borderWidth: 1, alignItems: 'center' },
  secondaryBtnText: { ...typography.labelLg },
  btnDisabled: { opacity: 0.6 },
});
