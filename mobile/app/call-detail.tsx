/**
 * app/call-detail.tsx — Post-call & scan detail report modal (Pixel Blue · Borderless Tonal).
 *
 * Shows final risk score, tier, duration, caller metadata, transcript,
 * playable local audio clip (via expo-audio), OS share report, and guidance.
 */

import { useAudioPlayer, useAudioPlayerStatus } from 'expo-audio';
import { useLocalSearchParams, useRouter } from 'expo-router';
import React, { useState } from 'react';
import { Pressable, ScrollView, Share, StyleSheet, Text, View } from 'react-native';

import { FlatWaveform } from '@/components/EditorialChrome';
import { radius } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
import { tierLabel, type InterventionTier } from '@/services/api';

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export default function CallDetailScreen() {
  const router = useRouter();
  const { colors, resolvedTheme, callSessions } = useApp();
  const isDark = resolvedTheme === 'dark';

  const callGreen = colors.callGreen ?? (isDark ? '#6DD58C' : '#146C2E');
  const warnBg = colors.warnContainer ?? (isDark ? '#3A2E14' : '#FEF7E0');
  const dangerBg = colors.dangerContainer ?? (isDark ? '#411818' : '#FCE8E6');
  const safeBg = isDark ? '#142B1E' : '#E6F4EA';

  const params = useLocalSearchParams<{
    sessionId?: string;
    title?: string;
    subtitle?: string;
    score?: string;
    tier?: string;
    verdict?: string;
    timestamp?: string;
  }>();

  const session = params.sessionId
    ? callSessions.find((s) => s.id === params.sessionId)
    : undefined;

  const [shareNote, setShareNote] = useState<string | null>(null);

  const player = useAudioPlayer(session?.audioUri ?? null);
  const playerStatus = useAudioPlayerStatus(player);

  const score = session ? session.score : Number(params.score ?? 0);
  const tier: InterventionTier = session
    ? session.tier
    : (params.tier as InterventionTier) ||
      (score >= 80 ? 'INTERVENE' : score >= 40 ? 'CHALLENGE' : 'MONITOR');

  const accent =
    tier === 'INTERVENE'
      ? colors.error
      : tier === 'CHALLENGE'
        ? colors.secondary
        : callGreen;
  const badgeBg =
    tier === 'INTERVENE'
      ? dangerBg
      : tier === 'CHALLENGE'
        ? warnBg
        : safeBg;
  const waveTone =
    tier === 'INTERVENE' ? 'intervene' : tier === 'CHALLENGE' ? 'challenge' : 'calm';

  const title = session
    ? session.calleeName || session.calleeNumber || 'Protected call'
    : params.title || 'Audio scan';
  const subtitle = session
    ? session.calleeNumber || 'In-app session'
    : params.subtitle || 'Uploaded audio file';
  const verdict = session ? session.alertTitle : params.verdict || 'Analysis complete';
  const timestamp = session
    ? new Date(session.startedAt).toLocaleString()
    : params.timestamp || '';

  const fallbackGuidance =
    tier === 'INTERVENE'
      ? [
          'Do not share OTPs, UPI PINs, or bank credentials.',
          'Hang up and verify the caller directly using an official number.',
        ]
      : tier === 'CHALLENGE'
        ? ['Pause and confirm the caller through a trusted secondary channel.']
        : ['No high-risk AI synthesis or scam patterns flagged in this check.'];

  const guidanceItems =
    session && session.guidance.length > 0 ? session.guidance : fallbackGuidance;

  const handleTogglePlayback = () => {
    if (!session?.audioUri) return;
    if (playerStatus.playing) {
      player.pause();
    } else {
      if (
        playerStatus.duration > 0 &&
        playerStatus.currentTime >= playerStatus.duration - 0.1
      ) {
        player.seekTo(0);
      }
      player.play();
    }
  };

  const handleShareReport = async () => {
    const lines = [
      `Hahlou Call Report: ${title}`,
      `Verdict: ${tierLabel(tier)} (${Math.round(score)}/100 risk)`,
      `Summary: ${verdict}`,
      session?.transcript?.trim() ? `Transcript: ${session.transcript.trim()}` : '',
    ].filter(Boolean);
    try {
      await Share.share({ message: lines.join('\n') });
    } catch {
      setShareNote('Unable to open share sheet on this device.');
    }
  };

  return (
    <ScrollView
      style={{ flex: 1, backgroundColor: colors.background }}
      contentContainerStyle={styles.content}
    >
      {/* Header Summary Card */}
      <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
        <View style={styles.rowBetween}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            {session ? 'Post-call report' : 'Audio scan report'}
          </Text>
          <View style={[styles.badgePill, { backgroundColor: badgeBg }]}>
            <Text style={[styles.badgeText, { color: accent }]}>
              {tierLabel(tier)}
            </Text>
          </View>
        </View>

        <Text style={[styles.title, { color: colors.onSurface }]}>{title}</Text>
        <Text style={[styles.metaSub, { color: colors.onSurfaceVariant }]}>
          {subtitle}
          {session ? ` · ${formatDuration(session.durationS)}` : ''}
        </Text>
        {timestamp ? (
          <Text style={[styles.metaSmall, { color: colors.onSurfaceVariant }]}>
            {timestamp}
          </Text>
        ) : null}

        <View
          style={[styles.divider, { backgroundColor: colors.outlineVariant }]}
        />

        <View style={styles.rowBetween}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Risk score
          </Text>
          <Text style={[styles.scoreValue, { color: accent }]}>
            {Math.round(score)} / 100
          </Text>
        </View>
        <Text style={[styles.verdictText, { color: colors.onSurface }]}>
          {verdict}
        </Text>
        <FlatWaveform tone={waveTone} height={44} />
      </View>

      {/* Evidence Chips */}
      {session && session.evidenceChips.length > 0 ? (
        <View style={styles.block}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Signals detected
          </Text>
          <View style={styles.chipWrap}>
            {session.evidenceChips.map((chip) => (
              <View
                key={chip}
                style={[styles.chip, { backgroundColor: colors.surfaceContainer }]}
              >
                <Text style={[styles.chipText, { color: colors.onSurface }]}>
                  {chip}
                </Text>
              </View>
            ))}
          </View>
        </View>
      ) : null}

      {/* Transcript */}
      {session ? (
        <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Transcript
          </Text>
          <Text style={[styles.bodyText, { color: colors.onSurface }]}>
            {session.transcript.trim()
              ? session.transcript
              : 'No phrase cues or transcript captured during this check.'}
          </Text>
        </View>
      ) : null}

      {/* Local Audio Clip Preview */}
      {session ? (
        <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
          <View style={styles.rowBetween}>
            <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
              Captured audio
            </Text>
            <Text style={[styles.metaSmall, { color: colors.onSurfaceVariant }]}>
              {session.chunksAnalyzed} clip{session.chunksAnalyzed === 1 ? '' : 's'} analyzed
            </Text>
          </View>
          {session.audioUri ? (
            <View style={styles.playbackRow}>
              <Pressable
                accessibilityRole="button"
                onPress={handleTogglePlayback}
                style={[
                  styles.playPill,
                  { backgroundColor: colors.primaryContainer },
                ]}
              >
                <Text style={[styles.playPillText, { color: colors.primary }]}>
                  {playerStatus.playing ? 'Pause clip' : 'Play last clip'}
                </Text>
              </Pressable>
              <Text style={[styles.metaSmall, { color: colors.onSurfaceVariant }]}>
                {formatDuration(playerStatus.currentTime)} /{' '}
                {formatDuration(playerStatus.duration)}
              </Text>
            </View>
          ) : (
            <Text style={[styles.bodyText, { color: colors.onSurfaceVariant }]}>
              No audio clip stored on this device for this check.
            </Text>
          )}
        </View>
      ) : null}

      {/* Guidance */}
      <View style={[styles.card, { backgroundColor: colors.surfaceLow }]}>
        <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
          Recommended action
        </Text>
        {guidanceItems.map((g, idx) => (
          <Text key={idx} style={[styles.bodyText, { color: colors.onSurface }]}>
            • {g}
          </Text>
        ))}
      </View>

      {shareNote ? (
        <Text style={[styles.metaSmall, { color: colors.onSurfaceVariant }]}>
          {shareNote}
        </Text>
      ) : null}

      {/* Bottom Pill Actions */}
      <View style={styles.actions}>
        <Pressable
          accessibilityRole="button"
          onPress={handleShareReport}
          style={({ pressed }) => [
            styles.secondaryPill,
            {
              backgroundColor: colors.surfaceContainer,
              opacity: pressed ? 0.84 : 1,
            },
          ]}
        >
          <Text style={[styles.secondaryPillText, { color: colors.onSurface }]}>
            Share report
          </Text>
        </Pressable>

        <Pressable
          accessibilityRole="button"
          onPress={() => router.back()}
          style={({ pressed }) => [
            styles.primaryPill,
            { backgroundColor: colors.primary, opacity: pressed ? 0.88 : 1 },
          ]}
        >
          <Text style={[styles.primaryPillText, { color: colors.onPrimary }]}>
            Done
          </Text>
        </Pressable>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: {
    paddingHorizontal: 20,
    paddingTop: 18,
    paddingBottom: 40,
    gap: 16,
  },
  card: {
    borderRadius: 20,
    padding: 18,
    gap: 10,
  },
  rowBetween: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    gap: 8,
  },
  badgePill: {
    borderRadius: radius.full,
    paddingHorizontal: 12,
    paddingVertical: 4,
  },
  badgeText: {
    fontSize: 12,
    fontWeight: '600',
  },
  title: {
    fontSize: 24,
    fontWeight: '600',
    letterSpacing: -0.4,
  },
  metaLabel: {
    fontSize: 13,
    fontWeight: '600',
  },
  metaSub: {
    fontSize: 14,
    fontVariant: ['tabular-nums'],
  },
  metaSmall: {
    fontSize: 12,
    fontVariant: ['tabular-nums'],
  },
  divider: {
    height: StyleSheet.hairlineWidth,
    marginVertical: 4,
  },
  scoreValue: {
    fontSize: 26,
    fontWeight: '700',
    fontVariant: ['tabular-nums'],
  },
  verdictText: {
    fontSize: 15,
    fontWeight: '500',
    lineHeight: 21,
  },
  block: {
    gap: 8,
  },
  chipWrap: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  chip: {
    borderRadius: radius.full,
    paddingHorizontal: 12,
    paddingVertical: 6,
  },
  chipText: {
    fontSize: 12,
    fontWeight: '500',
  },
  bodyText: {
    fontSize: 14,
    lineHeight: 20,
  },
  playbackRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    marginTop: 4,
  },
  playPill: {
    borderRadius: radius.full,
    paddingHorizontal: 16,
    paddingVertical: 10,
  },
  playPillText: {
    fontSize: 13,
    fontWeight: '600',
  },
  actions: {
    gap: 10,
    marginTop: 4,
  },
  primaryPill: {
    width: '100%',
    borderRadius: radius.full,
    paddingVertical: 15,
    alignItems: 'center',
  },
  primaryPillText: {
    fontSize: 15,
    fontWeight: '600',
  },
  secondaryPill: {
    width: '100%',
    borderRadius: radius.full,
    paddingVertical: 14,
    alignItems: 'center',
  },
  secondaryPillText: {
    fontSize: 14,
    fontWeight: '600',
  },
});
