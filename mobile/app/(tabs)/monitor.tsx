/**
 * app/(tabs)/monitor.tsx — Active protected call screen.
 *
 * Detection activates ONLY when the user taps "Start protected call".
 * When ended, saves a post-call report (score, tier, duration, transcript,
 * and last recorded audio chunk URI) and opens the Post-Call Report modal.
 */

import {
  AudioQuality,
  IOSOutputFormat,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
  type RecordingOptions,
} from 'expo-audio';
import { useLocalSearchParams, useRouter } from 'expo-router';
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
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
import {
  ApiError,
  analyzeContext,
  detectAudio,
  tierLabel,
  type FusedAssessment,
  type InterventionTier,
} from '@/services/api';

const CHUNK_DURATION_MS = 3000;

const WAV_RECORDING_OPTIONS: RecordingOptions = {
  isMeteringEnabled: false,
  extension: Platform.OS === 'ios' ? '.wav' : '.m4a',
  sampleRate: 16000,
  numberOfChannels: 1,
  bitRate: Platform.OS === 'ios' ? 256000 : 64000,
  android: {
    extension: '.m4a',
    sampleRate: 16000,
    outputFormat: 'mpeg4',
    audioEncoder: 'aac',
  },
  ios: {
    extension: '.wav',
    sampleRate: 16000,
    outputFormat: IOSOutputFormat.LINEARPCM,
    audioQuality: AudioQuality.HIGH,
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
  const router = useRouter();
  const { colors, addCallSession } = useApp();
  const params = useLocalSearchParams<{ name?: string; number?: string }>();

  const calleeName = params.name?.trim() || '';
  const calleeNumber = params.number?.trim() || '';

  const [isMonitoring, setIsMonitoring] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [chunksAnalyzed, setChunksAnalyzed] = useState(0);
  const [latestScore, setLatestScore] = useState<number>(0);
  const [latestProbAi, setLatestProbAi] = useState<number>(0);
  const [latestAssessment, setLatestAssessment] = useState<FusedAssessment | null>(null);
  const [transcript, setTranscript] = useState('');
  const [statusError, setStatusError] = useState<string | null>(null);

  const recorder = useAudioRecorder(WAV_RECORDING_OPTIONS);
  const isMonitoringRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const startedAtRef = useRef<string | null>(null);
  const lastAudioUriRef = useRef<string | null>(null);

  const cleanupRecorder = useCallback(async () => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    try {
      if (recorder.isRecording) {
        await recorder.stop();
      }
    } catch {
      // Recorder may already be stopped
    }
  }, [recorder]);

  useEffect(() => {
    return () => {
      isMonitoringRef.current = false;
      cleanupRecorder();
    };
  }, [cleanupRecorder]);

  const tier: InterventionTier =
    latestAssessment?.intervention_tier ??
    (latestScore >= 80 ? 'INTERVENE' : latestScore >= 40 ? 'CHALLENGE' : 'MONITOR');

  const endAndSaveSession = useCallback(async () => {
    isMonitoringRef.current = false;
    setIsMonitoring(false);
    await cleanupRecorder();

    const sessionId = `call_${Date.now()}`;
    addCallSession({
      id: sessionId,
      calleeName: calleeName || 'Protected session',
      calleeNumber,
      startedAt: startedAtRef.current || new Date().toISOString(),
      durationS: elapsedSec,
      score: latestScore,
      tier,
      verdict: latestAssessment?.verdict || 'SESSION_COMPLETE',
      alertTitle:
        latestAssessment?.alert_title ||
        (chunksAnalyzed === 0 && !transcript.trim()
          ? 'Session ended (no audio captured)'
          : 'Protected call completed'),
      transcript: transcript.trim(),
      evidenceChips: latestAssessment?.evidence_chips ?? [],
      guidance: latestAssessment?.user_guidance ?? [],
      audioUri: lastAudioUriRef.current,
      chunksAnalyzed,
    });

    router.push({
      pathname: '/call-detail',
      params: { sessionId },
    });
  }, [
    addCallSession,
    calleeName,
    calleeNumber,
    chunksAnalyzed,
    cleanupRecorder,
    elapsedSec,
    latestAssessment,
    latestScore,
    router,
    tier,
    transcript,
  ]);

  const recordLoop = async () => {
    while (isMonitoringRef.current) {
      try {
        await recorder.prepareToRecordAsync();
        recorder.record();

        await new Promise((resolve) => setTimeout(resolve, CHUNK_DURATION_MS));
        if (!isMonitoringRef.current) {
          try {
            if (recorder.isRecording) await recorder.stop();
          } catch {
            // ignore
          }
          break;
        }

        await recorder.stop();
        const uri = recorder.uri;
        if (!uri) continue;
        lastAudioUriRef.current = uri;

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

  const startCallSession = async () => {
    setStatusError(null);
    setElapsedSec(0);
    setChunksAnalyzed(0);
    setLatestAssessment(null);
    setLatestScore(0);
    setLatestProbAi(0);
    lastAudioUriRef.current = null;
    startedAtRef.current = new Date().toISOString();

    setIsMonitoring(true);
    isMonitoringRef.current = true;
    timerRef.current = setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);

    // Detection starts ONLY now. On iOS, live 3s WAV chunks record immediately.
    // On Android/web, timer + context phrase detection stays active honestly.
    if (Platform.OS === 'android') {
      setStatusError(
        'Session active for timing & live context analysis. Live mic capture in Expo Go emits M4A/AAC on Android (use Analyze for WAV/FLAC/OGG/MP3 clips).',
      );
      return;
    }
    if (Platform.OS === 'web') {
      setStatusError(
        'Session active for timing & live context analysis. Use iOS Expo Go or a cloud relay for live audio capture.',
      );
      return;
    }

    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) {
        setStatusError('Microphone permission denied — context analysis remains active.');
        return;
      }
      await setAudioModeAsync({
        allowsRecording: true,
        playsInSilentMode: true,
      });
      recordLoop();
    } catch (err: any) {
      setStatusError(err?.message || 'Failed to start microphone capture.');
    }
  };

  const checkTranscriptContext = async () => {
    const trimmed = transcript.trim();
    if (!trimmed) {
      setStatusError('Enter a caller statement first to run context analysis.');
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
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <EditorialHeader
        title="Protected Call"
        rightText={isMonitoring ? formatTimer(elapsedSec) : 'IDLE'}
      />
      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.topSection}>
          {/* Caller row */}
          <View
            style={[
              styles.sessionRow,
              { borderBottomColor: colors.outlineVariant },
            ]}
          >
            <View style={{ flex: 1 }}>
              <Text style={[styles.callerTitle, { color: colors.onSurface }]}>
                {calleeName || calleeNumber || 'New protected call'}
              </Text>
              <Text style={[styles.metaMono, { color: colors.onSurfaceVariant }]}>
                {calleeNumber || 'Detection activates only when you start the call'}
              </Text>
            </View>
            <Text style={[styles.sessionTimer, { color: accent }]}>
              {isMonitoring ? `${chunksAnalyzed} clips` : 'Ready'}
            </Text>
          </View>

          {/* Live Threat Score */}
          <View style={styles.scoreSection}>
            <View style={styles.scoreHeader}>
              <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
                Live threat score
              </Text>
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
            <Text style={[styles.headline, { color: colors.onSurface }]}>
              {latestAssessment?.alert_title ||
                (isMonitoring
                  ? 'Active call protection running'
                  : 'Tap Start call below to begin monitoring')}
            </Text>
          </View>

          {chips.length > 0 ? (
            <View style={styles.chipWrap}>
              {chips.map((chip) => (
                <View
                  key={chip}
                  style={[
                    styles.chip,
                    {
                      borderColor:
                        tier === 'INTERVENE'
                          ? colors.tertiary
                          : colors.outlineVariant,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      {
                        color:
                          tier === 'INTERVENE'
                            ? colors.tertiary
                            : colors.onSurfaceVariant,
                      },
                    ]}
                  >
                    {chip}
                  </Text>
                </View>
              ))}
            </View>
          ) : null}
        </View>

        <View
          style={[
            styles.waveSection,
            { borderColor: colors.outlineVariant },
          ]}
        >
          <View style={styles.waveMetaRow}>
            <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
              Call audio baseline
            </Text>
            <Text style={[styles.metaMono, { color: accent }]}>
              {tier === 'INTERVENE'
                ? 'High-risk pattern'
                : tier === 'CHALLENGE'
                  ? 'Elevated caution'
                  : isMonitoring
                    ? 'Listening'
                    : 'Standby'}
            </Text>
          </View>
          <FlatWaveform tone={waveTone} height={52} />
        </View>

        {/* Live Context Statement */}
        <View style={styles.contextSection}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Transcript / caller statement (saved to post-call report)
          </Text>
          <TextInput
            value={transcript}
            onChangeText={setTranscript}
            placeholder="e.g., Share the 6-digit OTP immediately to avoid arrest"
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
          <Pressable
            accessibilityRole="button"
            onPress={checkTranscriptContext}
            style={[
              styles.contextBtn,
              {
                borderColor: colors.outlineVariant,
                backgroundColor: colors.surfaceLow,
              },
            ]}
          >
            <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
              Check statement now
            </Text>
          </Pressable>
        </View>

        {statusError ? (
          <View style={[styles.errorBanner, { borderColor: colors.error }]}>
            <Text style={[styles.errorText, { color: colors.error }]}>
              {statusError}
            </Text>
          </View>
        ) : null}

        <View style={styles.actions}>
          {isMonitoring ? (
            <Pressable
              accessibilityRole="button"
              onPress={endAndSaveSession}
              style={[styles.primaryBtn, { backgroundColor: colors.error }]}
            >
              <Text style={[styles.primaryBtnText, { color: colors.onError }]}>
                End call & view report
              </Text>
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              onPress={startCallSession}
              style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
            >
              <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                Start protected call
              </Text>
            </Pressable>
          )}
          <View style={styles.rowBtns}>
            <Pressable
              accessibilityRole="button"
              onPress={handleAlertContact}
              style={[
                styles.flexSecondaryBtn,
                { borderColor: colors.outlineVariant },
              ]}
            >
              <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
                Alert contact
              </Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={() => router.back()}
              style={[
                styles.flexSecondaryBtn,
                { borderColor: colors.outlineVariant },
              ]}
            >
              <Text style={[styles.secondaryBtnText, { color: colors.onSurface }]}>
                Back
              </Text>
            </Pressable>
          </View>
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
    flexGrow: 1,
    justifyContent: 'space-between',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.lg,
    gap: spacing.lg,
  },
  topSection: {
    gap: spacing.md,
  },
  sessionRow: {
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: spacing.md,
  },
  callerTitle: {
    ...typography.titleMd,
  },
  sessionTimer: {
    ...typography.monoSm,
    fontVariant: ['tabular-nums'],
  },
  scoreSection: {
    gap: spacing.xs,
  },
  scoreHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'baseline',
  },
  metaLabel: {
    ...typography.labelMd,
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
  },
  chipText: {
    ...typography.labelMd,
  },
  waveSection: {
    paddingVertical: spacing.md,
    borderTopWidth: 1,
    borderBottomWidth: 1,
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
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    ...typography.bodyMd,
  },
  contextBtn: {
    paddingVertical: spacing.sm + 2,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
  },
  errorBanner: {
    paddingVertical: spacing.sm,
    borderTopWidth: 1,
    borderBottomWidth: 1,
  },
  errorText: {
    ...typography.bodyMd,
  },
  actions: {
    gap: spacing.sm,
  },
  primaryBtn: {
    width: '100%',
    paddingVertical: spacing.md,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  primaryBtnText: {
    ...typography.labelLg,
  },
  rowBtns: {
    flexDirection: 'row',
    gap: spacing.sm,
  },
  flexSecondaryBtn: {
    flex: 1,
    paddingVertical: spacing.sm + 2,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: 'center',
  },
  secondaryBtnText: {
    ...typography.labelLg,
  },
});
