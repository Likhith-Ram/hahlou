/**
 * app/call-detail.tsx — Post-call & scan detail report modal.
 *
 * Shows final risk score, tier, duration, caller metadata, transcript,
 * recorded audio reference, and safety guidance.
 */

import { useLocalSearchParams, useRouter } from 'expo-router';
import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { FlatWaveform } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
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
  const { colors, callSessions } = useApp();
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

  const score = session ? session.score : Number(params.score ?? 0);
  const tier: InterventionTier = session
    ? session.tier
    : (params.tier as InterventionTier) ||
      (score >= 80 ? 'INTERVENE' : score >= 40 ? 'CHALLENGE' : 'MONITOR');
  const accent =
    tier === 'INTERVENE'
      ? colors.tertiary
      : tier === 'CHALLENGE'
        ? colors.secondary
        : colors.primary;
  const waveTone =
    tier === 'INTERVENE' ? 'intervene' : tier === 'CHALLENGE' ? 'challenge' : 'calm';

  const title = session ? session.calleeName || session.calleeNumber || 'Protected call' : params.title || 'Audio scan';
  const subtitle = session
    ? session.calleeNumber || 'In-app session'
    : params.subtitle || 'Uploaded audio file';
  const verdict = session ? session.alertTitle : params.verdict || 'Analysis complete';
  const timestamp = session
    ? new Date(session.startedAt).toLocaleString()
    : params.timestamp || '';

  return (
    <ScrollView
      style={{ flex: 1, backgroundColor: colors.background }}
      contentContainerStyle={styles.content}
    >
      {/* Header Summary */}
      <View
        style={[
          styles.section,
          {
            backgroundColor: colors.surfaceLow,
            borderColor: colors.outlineVariant,
          },
        ]}
      >
        <View style={styles.rowBetween}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            {session ? 'Post-call report' : 'Audio scan report'}
          </Text>
          <View style={[styles.badge, { borderColor: accent }]}>
            <Text style={[styles.badgeText, { color: accent }]}>
              {tierLabel(tier)}
            </Text>
          </View>
        </View>

        <Text style={[styles.title, { color: colors.onSurface }]}>{title}</Text>
        <Text style={[styles.metaMono, { color: colors.onSurfaceVariant }]}>
          {subtitle}
          {session ? ` · ${formatDuration(session.durationS)}` : ''}
        </Text>
        {timestamp ? (
          <Text style={[styles.metaLabel, { color: colors.outline }]}>
            {timestamp}
          </Text>
        ) : null}

        <View style={[styles.divider, { backgroundColor: colors.outlineVariant }]} />

        <View style={styles.rowBetween}>
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Risk score
          </Text>
          <Text style={[styles.scoreValue, { color: accent }]}>
            {Math.round(score)}/100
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

      {/* Transcript */}
      {session ? (
        <View
          style={[
            styles.section,
            {
              backgroundColor: colors.surfaceLow,
              borderColor: colors.outlineVariant,
            },
          ]}
        >
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Transcript
          </Text>
          <Text style={[styles.bodyText, { color: colors.onSurface }]}>
            {session.transcript.trim()
              ? session.transcript
              : 'No transcript captured for this session. Live speech-to-text connects in Phase 2.'}
          </Text>
        </View>
      ) : null}

      {/* Audio */}
      {session ? (
        <View
          style={[
            styles.section,
            {
              backgroundColor: colors.surfaceLow,
              borderColor: colors.outlineVariant,
            },
          ]}
        >
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Audio recording
          </Text>
          <Text style={[styles.bodyText, { color: colors.onSurfaceVariant }]}>
            {session.audioUri
              ? `Last recorded chunk saved locally (${session.chunksAnalyzed} clips analyzed):\n${session.audioUri}`
              : 'No audio recording was captured on this device during the session.'}
          </Text>
        </View>
      ) : null}

      {/* Guidance */}
      {session && session.guidance.length > 0 ? (
        <View
          style={[
            styles.section,
            {
              backgroundColor: colors.surfaceLow,
              borderColor: colors.outlineVariant,
            },
          ]}
        >
          <Text style={[styles.metaLabel, { color: colors.onSurfaceVariant }]}>
            Recommended action
          </Text>
          {session.guidance.map((g, idx) => (
            <Text key={idx} style={[styles.bodyText, { color: colors.onSurface }]}>
              • {g}
            </Text>
          ))}
        </View>
      ) : null}

      <Pressable
        accessibilityRole="button"
        onPress={() => router.back()}
        style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
      >
        <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
          Done
        </Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: {
    padding: spacing.pageX,
    gap: spacing.lg,
    paddingBottom: spacing.xxxl,
  },
  section: {
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.lg,
    gap: spacing.sm,
  },
  rowBetween: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  badge: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: 2,
  },
  badgeText: {
    ...typography.labelSm,
  },
  title: {
    ...typography.headlineLg,
  },
  metaLabel: {
    ...typography.labelMd,
  },
  metaMono: {
    ...typography.monoSm,
  },
  divider: {
    height: 1,
    marginVertical: spacing.xs,
  },
  scoreValue: {
    ...typography.monoLg,
    fontVariant: ['tabular-nums'],
  },
  verdictText: {
    ...typography.bodyLg,
  },
  block: {
    gap: spacing.sm,
  },
  chipWrap: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: spacing.sm,
  },
  chip: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
  },
  chipText: {
    ...typography.labelMd,
  },
  bodyText: {
    ...typography.bodyMd,
  },
  primaryBtn: {
    paddingVertical: spacing.md,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  primaryBtnText: {
    ...typography.labelLg,
  },
});
