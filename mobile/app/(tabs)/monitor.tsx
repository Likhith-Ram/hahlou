/**
 * app/(tabs)/monitor.tsx — Active 15-second Call Check (Pixel Blue · Borderless Tonal).
 *
 * Detection activates ONLY when the user taps "Start 15s check".
 * Runs model chunks immediately on start (iOS WAV chunks + transcript context
 * on all platforms) and shows a calm 15s countdown bar.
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
import Svg, { Circle, Path } from 'react-native-svg';

import { useApp } from '@/context/AppContext';
import {
  ApiError,
  analyzeContext,
  detectAudio,
  type FusedAssessment,
  type InterventionTier,
} from '@/services/api';

const CHUNK_DURATION_MS = 3000;
const CHECK_WINDOW_SEC = 15;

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

function BackIcon({ color }: { color: string }) {
  return (
    <Svg width={22} height={22} viewBox="0 0 24 24" fill="none">
      <Path
        d="M15 6l-6 6 6 6"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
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
      <Circle cx={12} cy={12} r={9} stroke={color} strokeWidth={1.9} />
      <Path
        d="M8.5 12.2l2.3 2.3 4.7-4.8"
        stroke={color}
        strokeWidth={1.9}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

function PhoneOffIcon({ color }: { color: string }) {
  return (
    <Svg width={19} height={19} viewBox="0 0 24 24" fill="none">
      <Path
        d="M10.7 13.3a14 14 0 006.3 2.9l2-2a1.5 1.5 0 011.6-.3l2.2.8a1.5 1.5 0 011 1.4v2.9a1.5 1.5 0 01-1.6 1.5C11.1 19.7 4.3 12.9 3.5 1.8A1.5 1.5 0 015 .2h2.9a1.5 1.5 0 011.4 1l.8 2.2a1.5 1.5 0 01-.3 1.6l-2 2a14 14 0 002.9 6.3z"
        stroke={color}
        strokeWidth={1.8}
        strokeLinejoin="round"
        transform="rotate(135 12 12) scale(0.85) translate(2 2)"
      />
    </Svg>
  );
}

export default function MonitorScreen() {
  const router = useRouter();
  const { colors, resolvedTheme, addCallSession } = useApp();
  const isDark = resolvedTheme === 'dark';
  const params = useLocalSearchParams<{ name?: string; number?: string }>();

  const callGreen = isDark ? '#6DD58C' : '#146C2E';
  const safeSoftBg = isDark ? '#142B1E' : '#E6F4EA';
  const dangerSoftBg = isDark ? '#411818' : '#FCE8E6';
  const warnSoftBg = isDark ? '#3A2E14' : '#FEF7E0';

  const calleeName = params.name?.trim() || '';
  const calleeNumber = params.number?.trim() || '';

  const [isMonitoring, setIsMonitoring] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [chunksAnalyzed, setChunksAnalyzed] = useState(0);
  const [latestScore, setLatestScore] = useState<number>(0);
  const [latestProbAi, setLatestProbAi] = useState<number>(0);
  const [latestAssessment, setLatestAssessment] = useState<FusedAssessment | null>(null);
  const [transcript, setTranscript] = useState('');
  const [platformNote, setPlatformNote] = useState<string | null>(null);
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
    (latestScore >= 75 ? 'INTERVENE' : latestScore >= 40 ? 'CHALLENGE' : 'MONITOR');

  const isFlaggedAi = tier === 'INTERVENE' || latestProbAi >= 0.65 || latestScore >= 75;
  const checkComplete = elapsedSec >= CHECK_WINDOW_SEC;
  const remainingSec = Math.max(0, CHECK_WINDOW_SEC - elapsedSec);
  const progressPct = Math.min(100, Math.round((elapsedSec / CHECK_WINDOW_SEC) * 100));
  const isCalmSafe =
    isMonitoring &&
    checkComplete &&
    !isFlaggedAi &&
    tier === 'MONITOR' &&
    (chunksAnalyzed > 0 || Boolean(latestAssessment));
  const isNoAudioComplete =
    isMonitoring &&
    checkComplete &&
    !isFlaggedAi &&
    chunksAnalyzed === 0 &&
    !latestAssessment;

  const endAndSaveSession = useCallback(async () => {
    isMonitoringRef.current = false;
    setIsMonitoring(false);
    await cleanupRecorder();

    const sessionId = `call_${Date.now()}`;
    addCallSession({
      id: sessionId,
      calleeName: calleeName || 'Protected call',
      calleeNumber,
      startedAt: startedAtRef.current || new Date().toISOString(),
      durationS: elapsedSec,
      score: latestScore,
      tier,
      verdict: latestAssessment?.verdict || 'SESSION_COMPLETE',
      alertTitle:
        latestAssessment?.alert_title ||
        (isFlaggedAi
          ? 'AI voice alert triggered'
          : chunksAnalyzed === 0 && !transcript.trim()
            ? 'Check ended (no audio captured)'
            : 'Voice sounded natural'),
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
    isFlaggedAi,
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
          false,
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
          setStatusError('Too many requests. Waiting 10s before checking again.');
          await new Promise((resolve) => setTimeout(resolve, 10000));
        } else {
          setStatusError(
            err instanceof ApiError
              ? err.detail
              : err?.message || 'Could not analyze the latest audio clip.',
          );
          await new Promise((resolve) => setTimeout(resolve, 2000));
        }
      }
    }
  };

  const startCallSession = async () => {
    setStatusError(null);
    setPlatformNote(null);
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
      setElapsedSec((prev) => {
        const next = prev + 1;
        if (next >= CHECK_WINDOW_SEC) {
          if (timerRef.current) {
            clearInterval(timerRef.current);
            timerRef.current = null;
          }
          isMonitoringRef.current = false;
          try {
            if (recorder.isRecording) {
              recorder.stop().catch(() => {});
            }
          } catch {
            // ignore
          }
          return CHECK_WINDOW_SEC;
        }
        return next;
      });
    }, 1000);

    // Run context check immediately if user already typed a phrase.
    if (transcript.trim()) {
      analyzeContext(transcript.trim(), 'caller', 0)
        .then((ctx) => {
          setLatestAssessment(ctx.fused_assessment);
          setLatestScore(Math.round(ctx.fused_assessment.overall_risk_pct));
        })
        .catch(() => {});
    }

    if (Platform.OS === 'android' || Platform.OS === 'web') {
      setPlatformNote(
        'Mobile OS rules limit direct SIM-call audio capture in Expo Go, so phrase checking runs here while iOS also streams 3s microphone clips.',
      );
      return;
    }

    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) {
        setPlatformNote('Microphone access is off — you can still check caller phrases below.');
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
      setStatusError('Type a short caller phrase first.');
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
          : err?.message || 'Could not reach the analysis server.',
      );
    }
  };

  const handleAlertContact = () => {
    Alert.alert(
      'Alert trusted contact',
      'Call or message a trusted contact directly to verify who is on the line.',
    );
  };

  const accent = isFlaggedAi
    ? colors.error
    : tier === 'CHALLENGE'
      ? colors.secondary
      : isCalmSafe
        ? callGreen
        : colors.primary;

  const chips = (latestAssessment?.evidence_chips ?? []).filter(
    (c) => !/onnx|mobilenet|fallback/i.test(c),
  );

  const initials = (calleeName || calleeNumber || 'P').charAt(0).toUpperCase();

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top', 'bottom']}
    >
      {/* Minimal Header (no bottom tab bar) */}
      <View style={styles.topBar}>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Back"
          onPress={() => router.back()}
          style={[styles.iconCircle, { backgroundColor: colors.surfaceLow }]}
        >
          <BackIcon color={colors.onSurface} />
        </Pressable>
        <Text style={[styles.topBarTitle, { color: colors.onSurfaceVariant }]}>
          {isMonitoring ? formatTimer(elapsedSec) : '15s call check'}
        </Text>
        <View style={styles.iconSpacer} />
      </View>

      <ScrollView
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
      >
        {/* Caller Identity */}
        <View style={styles.callerHero}>
          <View
            style={[
              styles.avatarCircle,
              {
                backgroundColor: isFlaggedAi
                  ? dangerSoftBg
                  : isCalmSafe
                    ? safeSoftBg
                    : colors.primaryContainer,
              },
            ]}
          >
            <Text
              style={[
                styles.avatarText,
                {
                  color: isFlaggedAi
                    ? colors.error
                    : isCalmSafe
                      ? callGreen
                      : colors.primary,
                },
              ]}
            >
              {initials}
            </Text>
          </View>
          <Text style={[styles.callerName, { color: colors.onSurface }]} numberOfLines={1}>
            {calleeName || calleeNumber || 'Protected call'}
          </Text>
          <Text style={[styles.callerNumber, { color: colors.onSurfaceVariant }]}>
            {calleeNumber || '15-second voice & scam phrase check'}
          </Text>
        </View>

        {/* 15-Second Automatic Check Window Card */}
        <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
          <View style={styles.rowBetween}>
            <Text style={[styles.cardTitle, { color: colors.onSurface }]}>
              {isMonitoring
                ? checkComplete
                  ? '15s check complete'
                  : `Checking call audio · ${remainingSec}s left`
                : 'Ready to check'}
            </Text>
            <Text style={[styles.scoreBadgeText, { color: accent }]}>
              {latestScore} / 100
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
                  width: `${isMonitoring ? Math.max(5, progressPct) : 0}%`,
                  backgroundColor: accent,
                },
              ]}
            />
          </View>

          <View style={styles.rowBetween}>
            <Text style={[styles.metaText, { color: colors.onSurfaceVariant }]}>
              {isMonitoring
                ? chunksAnalyzed > 0
                  ? `${chunksAnalyzed} audio clip${chunksAnalyzed === 1 ? '' : 's'} checked`
                  : 'Listening for audio & phrases'
                : 'Checks the first 15 seconds automatically'}
            </Text>
            <Text style={[styles.metaText, { color: colors.onSurfaceVariant }]}>
              {isMonitoring ? `${Math.min(elapsedSec, CHECK_WINDOW_SEC)}s / 15s` : '0s / 15s'}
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
                      backgroundColor: isFlaggedAi
                        ? dangerSoftBg
                        : tier === 'CHALLENGE'
                          ? warnSoftBg
                          : colors.surfaceContainer,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      {
                        color: isFlaggedAi
                          ? colors.error
                          : tier === 'CHALLENGE'
                            ? colors.secondary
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

        {/* Prominent Red Alert Button when AI-generated */}
        {isFlaggedAi ? (
          <Pressable
            accessibilityRole="button"
            onPress={endAndSaveSession}
            style={({ pressed }) => [
              styles.aiAlertBtn,
              { backgroundColor: colors.error, opacity: pressed ? 0.88 : 1 },
            ]}
          >
            <AlertIcon color={colors.onError} />
            <Text style={[styles.aiAlertBtnText, { color: colors.onError }]}>
              AI voice alert — End call
            </Text>
          </Pressable>
        ) : null}

        {/* Calm Green Safe Confirmation Banner after 15s (only when audio/phrases were actually analyzed) */}
        {isCalmSafe ? (
          <View
            accessibilityLiveRegion="polite"
            style={[styles.safeBanner, { backgroundColor: safeSoftBg }]}
          >
            <CheckCircleIcon color={callGreen} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={[styles.safeBannerTitle, { color: callGreen }]}>
                Voice sounds natural
              </Text>
              <Text style={[styles.safeBannerSub, { color: colors.onSurfaceVariant }]}>
                No AI voice cues detected during the 15-second check.
              </Text>
            </View>
          </View>
        ) : null}

        {/* Honest neutral banner when 15s finished with zero audio/phrases analyzed */}
        {isNoAudioComplete ? (
          <View
            accessibilityLiveRegion="polite"
            style={[styles.safeBanner, { backgroundColor: colors.surfaceContainer }]}
          >
            <AlertIcon color={colors.onSurfaceVariant} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={[styles.safeBannerTitle, { color: colors.onSurface }]}>
                15-second check finished — no audio analyzed
              </Text>
              <Text style={[styles.safeBannerSub, { color: colors.onSurfaceVariant }]}>
                No audio clips or phrases were checked. Add what the caller said or use Check for a recording.
              </Text>
            </View>
          </View>
        ) : null}

        {/* Calm Caution Banner */}
        {isMonitoring && !isFlaggedAi && tier === 'CHALLENGE' ? (
          <View style={[styles.safeBanner, { backgroundColor: warnSoftBg }]}>
            <AlertIcon color={colors.secondary} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={[styles.safeBannerTitle, { color: colors.secondary }]}>
                Use caution on this call
              </Text>
              <Text style={[styles.safeBannerSub, { color: colors.onSurfaceVariant }]}>
                Avoid sharing OTPs or banking details until you verify the caller.
              </Text>
            </View>
          </View>
        ) : null}

        {/* Honest Platform Note (calm neutral tonal box, not an error dump) */}
        {platformNote ? (
          <View style={[styles.noteCard, { backgroundColor: colors.surfaceContainer }]}>
            <Text style={[styles.noteText, { color: colors.onSurfaceVariant }]}>
              {platformNote}
            </Text>
          </View>
        ) : null}

        {/* Caller Phrase Context Check */}
        <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
          <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>
            What is the caller saying?
          </Text>
          <TextInput
            value={transcript}
            onChangeText={setTranscript}
            placeholder="e.g., Share the 6-digit OTP to unlock your account"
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
          <Pressable
            accessibilityRole="button"
            onPress={checkTranscriptContext}
            style={({ pressed }) => [
              styles.softPillBtn,
              {
                backgroundColor: colors.surfaceContainer,
                opacity: pressed ? 0.84 : 1,
              },
            ]}
          >
            <Text style={[styles.softPillBtnText, { color: colors.primary }]}>
              Check phrase now
            </Text>
          </Pressable>
        </View>

        {statusError ? (
          <View style={[styles.noteCard, { backgroundColor: dangerSoftBg }]}>
            <Text style={[styles.noteText, { color: colors.error }]}>
              {statusError}
            </Text>
          </View>
        ) : null}

        {/* Bottom Primary Call Controls */}
        <View style={styles.actions}>
          {isMonitoring ? (
            <Pressable
              accessibilityRole="button"
              onPress={endAndSaveSession}
              style={({ pressed }) => [
                styles.primaryPill,
                { backgroundColor: colors.error, opacity: pressed ? 0.88 : 1 },
              ]}
            >
              <PhoneOffIcon color={colors.onError} />
              <Text style={[styles.primaryPillText, { color: colors.onError }]}>
                {isFlaggedAi ? 'End & report' : 'End call'}
              </Text>
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              onPress={startCallSession}
              style={({ pressed }) => [
                styles.primaryPill,
                { backgroundColor: colors.primary, opacity: pressed ? 0.88 : 1 },
              ]}
            >
              <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
                Start 15s check
              </Text>
            </Pressable>
          )}

          <Pressable
            accessibilityRole="button"
            onPress={handleAlertContact}
            style={({ pressed }) => [
              styles.secondaryPill,
              {
                backgroundColor: colors.surfaceContainer,
                opacity: pressed ? 0.84 : 1,
              },
            ]}
          >
            <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
              Warn trusted contact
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
  },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 4,
  },
  iconCircle: {
    width: 40,
    height: 40,
    borderRadius: 9999,
    alignItems: 'center',
    justifyContent: 'center',
  },
  iconSpacer: {
    width: 40,
    height: 40,
  },
  topBarTitle: {
    fontSize: 15,
    fontWeight: '600',
    fontVariant: ['tabular-nums'],
  },
  content: {
    paddingHorizontal: 20,
    paddingTop: 12,
    paddingBottom: 32,
    gap: 16,
  },
  callerHero: {
    alignItems: 'center',
    gap: 8,
    paddingVertical: 10,
  },
  avatarCircle: {
    width: 72,
    height: 72,
    borderRadius: 9999,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 4,
  },
  avatarText: {
    fontSize: 30,
    fontWeight: '600',
  },
  callerName: {
    fontSize: 26,
    fontWeight: '600',
    letterSpacing: -0.4,
  },
  callerNumber: {
    fontSize: 14,
  },
  card: {
    borderRadius: 20,
    padding: 18,
    gap: 12,
  },
  rowBetween: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: 8,
  },
  cardTitle: {
    fontSize: 16,
    fontWeight: '600',
    flex: 1,
  },
  scoreBadgeText: {
    fontSize: 15,
    fontWeight: '700',
    fontVariant: ['tabular-nums'],
  },
  progressTrack: {
    height: 10,
    borderRadius: 9999,
    overflow: 'hidden',
    width: '100%',
  },
  progressFill: {
    height: 10,
    borderRadius: 9999,
  },
  metaText: {
    fontSize: 13,
    fontVariant: ['tabular-nums'],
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
  aiAlertBtn: {
    width: '100%',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
    borderRadius: 9999,
    paddingVertical: 16,
    paddingHorizontal: 20,
  },
  aiAlertBtnText: {
    fontSize: 16,
    fontWeight: '700',
  },
  safeBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderRadius: 20,
    paddingHorizontal: 16,
    paddingVertical: 14,
  },
  safeBannerTitle: {
    fontSize: 15,
    fontWeight: '600',
  },
  safeBannerSub: {
    fontSize: 13,
    lineHeight: 18,
  },
  noteCard: {
    borderRadius: 16,
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  noteText: {
    fontSize: 13,
    lineHeight: 19,
  },
  fieldLabel: {
    fontSize: 15,
    fontWeight: '600',
  },
  tonalInput: {
    borderRadius: 16,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 15,
    lineHeight: 20,
    minHeight: 48,
  },
  softPillBtn: {
    borderRadius: 9999,
    paddingVertical: 12,
    alignItems: 'center',
  },
  softPillBtnText: {
    fontSize: 14,
    fontWeight: '600',
  },
  actions: {
    gap: 10,
    marginTop: 4,
  },
  primaryPill: {
    width: '100%',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
    borderRadius: 9999,
    paddingVertical: 16,
  },
  primaryPillText: {
    fontSize: 16,
    fontWeight: '600',
  },
  secondaryPill: {
    width: '100%',
    borderRadius: 9999,
    paddingVertical: 14,
    alignItems: 'center',
  },
  secondaryPillText: {
    fontSize: 14,
    fontWeight: '600',
  },
});
