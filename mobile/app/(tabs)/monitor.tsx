/**
 * app/(tabs)/monitor.tsx — Live Monitor screen matching Stitch LiveMonitor.html.
 *
 * MVP prototype note:
 * - On iOS, records 3-second Linear PCM WAV chunks and posts each to /analyze
 *   (fits within the backend's 30 req/min default limit).
 * - On Android, expo-av does not emit raw PCM WAV natively (it writes AAC/M4A),
 *   so the screen surfaces that constraint honestly instead of failing silently.
 * - Includes real-time transcript context checking via POST /api/context/analyze.
 */

import { Audio } from 'expo-av';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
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

import { EditorialHeader, FlatWaveform } from '@/components/EditorialChrome';
import { colors, radius, spacing, typography } from '@/constants/Colors';
import {
  ApiError,
  analyzeContext,
  detectAudio,
  tierLabel,
  type FusedAssessment,
  type InterventionTier,
} from '@/services/api';

const CHUNK_DURATION_MS = 3000;

const WAV_RECORDING_OPTIONS: Audio.RecordingOptions = {
  isMeteringEnabled: false,
  android: {
    extension: '.m4a',
    outputFormat: Audio.AndroidOutputFormat.MPEG_4,
    audioEncoder: Audio.AndroidAudioEncoder.AAC,
    sampleRate: 16000,
    numberOfChannels: 1,
    bitRate: 64000,
  },
  ios: {
    extension: '.wav',
    outputFormat: Audio.IOSOutputFormat.LINEARPCM,
    audioQuality: Audio.IOSAudioQuality.HIGH,
    sampleRate: 16000,
    numberOfChannels: 1,
    bitRate: 256000,
    linearPCMBitDepth: 16,
    linearPCMIsBigEndian: false,
    linearPCMIsFloat: false,
  },
  web: {
    mimeType: 'audio/webm',
    bitsPerSecond: 64000,
  },
};

function formatTimer(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export default function MonitorScreen() {
  const [isMonitoring, setIsMonitoring] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [chunksAnalyzed, setChunksAnalyzed] = useState(0);
  const [latestScore, setLatestScore] = useState<number>(0);
  const [latestProbAi, setLatestProbAi] = useState<number>(0);
  const [latestAssessment, setLatestAssessment] = useState<FusedAssessment | null>(null);
  const [transcript, setTranscript] = useState('');
  const [statusError, setStatusError] = useState<string | null>(null);

  const isMonitoringRef = useRef(false);
  const recordingRef = useRef<Audio.Recording | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopMonitoring = useCallback(async () => {
    isMonitoringRef.current = false;
    setIsMonitoring(false);
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (recordingRef.current) {
      try {
        await recordingRef.current.stopAndUnloadAsync();
      } catch {
        // Recording may already be unloaded
      }
      recordingRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      stopMonitoring();
    };
  }, [stopMonitoring]);

  const recordLoop = async () => {
    while (isMonitoringRef.current) {
      try {
        const { recording } = await Audio.Recording.createAsync(WAV_RECORDING_OPTIONS);
        recordingRef.current = recording;

        await new Promise((resolve) => setTimeout(resolve, CHUNK_DURATION_MS));
        if (!isMonitoringRef.current) {
          try {
            await recording.stopAndUnloadAsync();
          } catch {
            // ignore
          }
          break;
        }

        await recording.stopAndUnloadAsync();
        const uri = recording.getURI();
        recordingRef.current = null;
        if (!uri) continue;

        const res = await detectAudio(
          uri,
          `chunk_${Date.now()}.wav`,
          'audio/wav',
          transcript,
        );
        setChunksAnalyzed((prev) => prev + 1);
        setLatestProbAi(res.probability);
        if (res.fused_assessment) {
          setLatestAssessment(res.fused_assessment);
          setLatestScore(Math.round(res.fused_assessment.overall_risk_pct));
        } else {
          setLatestScore(Math.round(res.probability * 100));
        }
        setStatusError(null);
      } catch (err: any) {
        if (err instanceof ApiError && err.statusCode === 429) {
          setStatusError('Rate limit reached. Pausing 10 s before retrying.');
          await new Promise((resolve) => setTimeout(resolve, 10000));
        } else {
          setStatusError(
            err instanceof ApiError
              ? err.detail
              : err?.message || 'Chunk upload failed.',
          );
          await new Promise((resolve) => setTimeout(resolve, 2000));
        }
      }
    }
  };

  const startMonitoring = async () => {
    if (Platform.OS === 'android') {
      setStatusError(
        'Live mic capture in Expo Go emits M4A/AAC on Android, which needs backend ffmpeg decoding. Use the Analyze tab with WAV/FLAC/OGG/MP3 or test context phrases below.',
      );
      return;
    }
    if (Platform.OS === 'web') {
      setStatusError(
        'Use the Next.js web dashboard for live browser microphone streaming (/stream WebSocket).',
      );
      return;
    }
    try {
      setStatusError(null);
      const perm = await Audio.requestPermissionsAsync();
      if (!perm.granted) {
        Alert.alert('Permission required', 'Microphone access is needed for live monitoring.');
        return;
      }
      await Audio.setAudioModeAsync({
        allowsRecordingIOS: true,
        playsInSilentModeIOS: true,
      });

      setElapsedSec(0);
      setChunksAnalyzed(0);
      setIsMonitoring(true);
      isMonitoringRef.current = true;

      timerRef.current = setInterval(() => {
        setElapsedSec((prev) => prev + 1);
      }, 1000);

      recordLoop();
    } catch (err: any) {
      setStatusError(err?.message || 'Failed to start monitoring.');
    }
  };

  const checkTranscriptContext = async () => {
    const trimmed = transcript.trim();
    if (!trimmed) {
      setStatusError('Enter a caller phrase first to run context threat analysis.');
      return;
    }
    try {
      setStatusError(null);
      const ctx = await analyzeContext(trimmed, 'caller', latestProbAi);
      setLatestAssessment(ctx.fused_assessment);
      setLatestScore(Math.round(ctx.fused_assessment.overall_risk_pct));
    } catch (err: any) {
      setStatusError(
        err instanceof ApiError
          ? err.detail
          : err?.message || 'Could not reach context analysis endpoint.',
      );
    }
  };

  const handleAlertContact = () => {
    Alert.alert(
      'Alert trusted contact',
      'Automated SMS dispatch is not enabled in v1. Call or message your trusted contact directly to verify the caller.',
    );
  };

  const tier: InterventionTier = latestAssessment?.intervention_tier ?? (
    latestScore >= 80 ? 'INTERVENE' : latestScore >= 40 ? 'CHALLENGE' : 'MONITOR'
  );
  const accent =
    tier === 'INTERVENE'
      ? colors.tertiary
      : tier === 'CHALLENGE'
        ? colors.secondary
        : colors.primary;
  const waveTone =
    tier === 'INTERVENE' ? 'intervene' : tier === 'CHALLENGE' ? 'challenge' : 'calm';
  const chips = latestAssessment?.evidence_chips ?? [];

  return (
    <SafeAreaView style={styles.safeArea} edges={['top']}>
      <EditorialHeader />
      <ScrollView
        style={styles.scroll}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.topSection}>
          {/* Active Session Metadata */}
          <View style={styles.sessionRow}>
            <Text style={styles.sessionLabel}>
              {isMonitoring ? `Live session · ${chunksAnalyzed} clips` : 'Session idle'}
            </Text>
            <Text style={[styles.sessionTimer, { color: tier === 'INTERVENE' ? colors.tertiary : colors.onSurfaceVariant }]}>
              {formatTimer(elapsedSec)}
            </Text>
          </View>

          {/* Live Threat Score */}
          <View style={styles.scoreSection}>
            <View style={styles.scoreHeader}>
              <Text style={styles.metaLabel}>Live threat score</Text>
              <Text
                style={[
                  styles.metaLabel,
                  { color: tier === 'INTERVENE' ? colors.error : accent },
                ]}
              >
                {tierLabel(tier)}
              </Text>
            </View>
            <Text style={[styles.scoreNumber, { color: accent }]}>
              {latestScore}/100
            </Text>
            <Text style={styles.headline}>
              {latestAssessment?.alert_title ||
                (isMonitoring
                  ? 'Listening in 3-second audio windows'
                  : 'Ready to monitor speaker audio or check call phrases')}
            </Text>
          </View>

          {/* Evidence Chips */}
          {chips.length > 0 ? (
            <View style={styles.chipWrap}>
              {chips.map((chip) => (
                <View
                  key={chip}
                  style={[
                    styles.chip,
                    tier === 'INTERVENE' && { borderColor: colors.tertiary },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      tier === 'INTERVENE' && { color: colors.tertiary },
                    ]}
                  >
                    {chip}
                  </Text>
                </View>
              ))}
            </View>
          ) : null}
        </View>

        {/* Flat Waveform */}
        <View style={styles.waveSection}>
          <View style={styles.waveMetaRow}>
            <Text style={styles.metaLabel}>Live call audio</Text>
            <Text style={[styles.metaMono, { color: accent }]}>
              {tier === 'INTERVENE'
                ? 'High-risk pattern'
                : tier === 'CHALLENGE'
                  ? 'Elevated caution'
                  : 'Baseline'}
            </Text>
          </View>
          <FlatWaveform tone={waveTone} height={56} />
        </View>

        {/* Optional Context Phrase Check */}
        <View style={styles.contextSection}>
          <Text style={styles.metaLabel}>Check caller statement (context layer)</Text>
          <TextInput
            value={transcript}
            onChangeText={setTranscript}
            placeholder="e.g., Share the 6-digit OTP immediately to avoid arrest"
            placeholderTextColor={colors.outline}
            multiline
            style={styles.textInput}
          />
          <Pressable
            accessibilityRole="button"
            onPress={checkTranscriptContext}
            style={styles.contextBtn}
          >
            <Text style={styles.secondaryBtnText}>Analyze statement</Text>
          </Pressable>
        </View>

        {statusError ? (
          <View style={styles.errorBanner}>
            <Text style={styles.errorText}>{statusError}</Text>
          </View>
        ) : null}

        {/* Intervention Actions */}
        <View style={styles.actions}>
          {isMonitoring ? (
            <Pressable
              accessibilityRole="button"
              onPress={stopMonitoring}
              style={styles.destructiveBtn}
            >
              <Text style={styles.destructiveBtnText}>End monitoring</Text>
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              onPress={startMonitoring}
              style={tier === 'INTERVENE' ? styles.destructiveBtn : styles.primaryBtn}
            >
              <Text
                style={
                  tier === 'INTERVENE'
                    ? styles.destructiveBtnText
                    : styles.primaryBtnText
                }
              >
                Start monitoring
              </Text>
            </Pressable>
          )}

          <Pressable
            accessibilityRole="button"
            onPress={handleAlertContact}
            style={styles.secondaryBtn}
          >
            <Text style={styles.secondaryBtnText}>Alert trusted contact</Text>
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
    paddingVertical: spacing.xl,
    gap: spacing.lg,
  },
  topSection: {
    gap: spacing.lg,
  },
  sessionRow: {
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.outlineVariant,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  sessionLabel: {
    ...typography.monoMd,
    color: colors.onSurface,
  },
  sessionTimer: {
    ...typography.monoMd,
    fontVariant: ['tabular-nums'],
  },
  scoreSection: {
    gap: spacing.sm,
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
  metaMono: {
    ...typography.monoSm,
  },
  scoreNumber: {
    ...typography.monoLg,
    fontVariant: ['tabular-nums'],
  },
  headline: {
    ...typography.headlineSm,
    color: colors.onSurface,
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
  waveSection: {
    paddingVertical: spacing.md,
    borderTopWidth: 1,
    borderBottomWidth: 1,
    borderColor: colors.outlineVariant,
    gap: spacing.sm,
  },
  waveMetaRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  contextSection: {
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
  contextBtn: {
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.outlineVariant,
    alignItems: 'center',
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
  actions: {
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
  destructiveBtn: {
    width: '100%',
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.sm,
    backgroundColor: colors.error,
    alignItems: 'center',
  },
  destructiveBtnText: {
    ...typography.labelLg,
    color: colors.onError,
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
});
