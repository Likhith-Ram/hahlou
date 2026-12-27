/**
 * components/EditorialChrome.tsx — Shared Stitch DESIGN.md header and flat waveform.
 */

import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { SymbolView } from 'expo-symbols';

import { colors, spacing, typography } from '@/constants/Colors';

export function EditorialHeader() {
  return (
    <View style={styles.header}>
      <View style={styles.brandRow}>
        <SymbolView
          name={{ ios: 'shield.fill', android: 'shield', web: 'shield' }}
          tintColor={colors.primary}
          size={16}
        />
        <Text style={styles.brandTitle}>Hahlou</Text>
      </View>
      <Text style={styles.langTag}>HI · TA · TE · EN</Text>
    </View>
  );
}

const CALM_BARS = [
  8, 16, 12, 24, 10, 32, 20, 6, 14, 36, 24, 12, 28, 44, 20, 8, 34, 16, 26, 40,
  18, 10, 30, 22, 12, 36, 16, 8, 24, 14, 28, 12, 6, 10,
];

const ELEVATED_BARS = [
  12, 28, 20, 40, 16, 44, 32, 8, 24, 48, 32, 16, 36, 48, 28, 12, 40, 24, 36, 44,
  20, 16, 40, 28, 16, 44, 32, 8, 32, 20, 36, 16, 8, 20,
];

interface FlatWaveformProps {
  tone?: 'calm' | 'challenge' | 'intervene';
  height?: number;
}

/**
 * Pure React Native hairline bar waveform (zero SVG dependency, zero glow/gradient).
 */
export function FlatWaveform({ tone = 'calm', height = 56 }: FlatWaveformProps) {
  const bars = tone === 'intervene' ? ELEVATED_BARS : CALM_BARS;
  const barColor =
    tone === 'intervene'
      ? colors.tertiary
      : tone === 'challenge'
        ? colors.secondary
        : colors.primary;

  return (
    <View
      accessible
      accessibilityRole="image"
      accessibilityLabel={
        tone === 'intervene'
          ? 'Waveform showing elevated high-risk speech pattern'
          : tone === 'challenge'
            ? 'Waveform showing cautious speech pattern'
            : 'Calm acoustic baseline waveform'
      }
      style={[styles.waveWrap, { height }]}
    >
      <View style={styles.axisLine} />
      <View style={styles.barsRow}>
        {bars.map((h, i) => (
          <View
            key={i}
            style={[
              styles.bar,
              {
                height: Math.min(h, height - 4),
                backgroundColor: barColor,
              },
            ]}
          />
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    paddingHorizontal: spacing.pageX,
    paddingTop: spacing.lg,
    paddingBottom: spacing.lg,
    borderBottomWidth: 1,
    borderBottomColor: colors.outlineVariant,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: colors.surface,
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.sm,
  },
  brandTitle: {
    ...typography.titleMd,
    color: colors.onSurface,
  },
  langTag: {
    ...typography.monoSm,
    color: colors.onSurfaceVariant,
  },
  waveWrap: {
    width: '100%',
    justifyContent: 'center',
    position: 'relative',
  },
  axisLine: {
    position: 'absolute',
    left: 0,
    right: 0,
    height: 1,
    backgroundColor: colors.outlineVariant,
  },
  barsRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    width: '100%',
  },
  bar: {
    width: 2,
  },
});
