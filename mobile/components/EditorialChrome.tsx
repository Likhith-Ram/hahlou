/**
 * components/EditorialChrome.tsx — Theme-aware shared header and flat waveform.
 */

import { SymbolView } from 'expo-symbols';
import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';

interface EditorialHeaderProps {
  title?: string;
  rightText?: string;
  rightSlot?: React.ReactNode;
}

export function EditorialHeader({
  title = 'Hahlou',
  rightText = 'HI · TA · TE · EN',
  rightSlot,
}: EditorialHeaderProps) {
  const { colors } = useApp();

  return (
    <View
      style={[
        styles.header,
        {
          borderBottomColor: colors.outlineVariant,
          backgroundColor: colors.surface,
        },
      ]}
    >
      <View style={styles.brandRow}>
        <SymbolView
          name={{ ios: 'shield.fill', android: 'shield', web: 'shield' }}
          tintColor={colors.primary}
          size={17}
        />
        <Text style={[styles.brandTitle, { color: colors.onSurface }]}>
          {title}
        </Text>
      </View>
      {rightSlot ?? (
        <Text style={[styles.langTag, { color: colors.onSurfaceVariant }]}>
          {rightText}
        </Text>
      )}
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

export function FlatWaveform({ tone = 'calm', height = 56 }: FlatWaveformProps) {
  const { colors } = useApp();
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
      <View style={[styles.axisLine, { backgroundColor: colors.outlineVariant }]} />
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
    paddingTop: spacing.md,
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  brandRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.sm,
  },
  brandTitle: {
    ...typography.titleMd,
  },
  langTag: {
    ...typography.monoSm,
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
