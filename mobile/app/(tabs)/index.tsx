/**
 * app/(tabs)/index.tsx — Shield (Home) screen matching Stitch ShieldHome.html.
 *
 * Displays honest live backend/model status, flat acoustic baseline waveform,
 * and a 3-column hairline ledger backed by GET /api/stats.
 */

import { useFocusEffect, useRouter } from 'expo-router';
import React, { useCallback, useState } from 'react';
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader, FlatWaveform } from '@/components/EditorialChrome';
import { colors, radius, spacing, typography } from '@/constants/Colors';
import {
  API_BASE_URL,
  checkHealth,
  getStats,
  type HealthResponse,
  type HistoryStats,
} from '@/services/api';

export default function ShieldScreen() {
  const router = useRouter();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [stats, setStats] = useState<HistoryStats | null>(null);
  const [offlineError, setOfflineError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      const [h, s] = await Promise.all([
        checkHealth(),
        getStats().catch(() => null),
      ]);
      setHealth(h);
      setStats(s?.stats ?? null);
      setOfflineError(null);
    } catch {
      setHealth(null);
      setStats(null);
      setOfflineError(`Backend unreachable at ${API_BASE_URL}`);
    } finally {
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      loadStatus();
    }, [loadStatus]),
  );

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    loadStatus();
  }, [loadStatus]);

  const isHealthy = health?.status === 'healthy' && health.model_loaded;
  const statusLabel = offlineError
    ? 'Engine offline'
    : !health
      ? 'Checking engine status'
      : isHealthy
        ? 'Active voice shield'
        : 'Model unavailable';
  const statusDotColor = offlineError
    ? colors.error
    : isHealthy
      ? colors.primary
      : colors.secondary;

  return (
    <SafeAreaView style={styles.safeArea} edges={['top']}>
      <EditorialHeader />
      <ScrollView
        style={styles.scroll}
        contentContainerStyle={styles.content}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={onRefresh}
            tintColor={colors.primary}
          />
        }
      >
        {/* Active Shield Status */}
        <View style={styles.heroSection}>
          <View style={styles.statusRow}>
            <View style={[styles.statusDot, { backgroundColor: statusDotColor }]} />
            <Text style={[styles.statusText, { color: statusDotColor }]}>
              {statusLabel}
            </Text>
          </View>

          <Text style={styles.displayTitle}>Protected on every call</Text>
          <Text style={styles.bodyCopy}>
            Listening quietly for synthetic speech patterns and urgent scam cues
            across Hindi, Tamil, Telugu, and English.
          </Text>

          {offlineError ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Retry connecting to backend"
              onPress={onRefresh}
              style={styles.offlineNotice}
            >
              <Text style={styles.offlineText}>{offlineError}</Text>
              <Text style={styles.offlineRetry}>
                Set EXPO_PUBLIC_API_URL for a physical device · Tap to retry
              </Text>
            </Pressable>
          ) : null}
        </View>

        {/* Flat Acoustic Baseline */}
        <View style={styles.waveSection}>
          <View style={styles.waveMetaRow}>
            <Text style={styles.metaLabel}>Acoustic baseline</Text>
            <Text style={styles.metaMono}>16 kHz · FastAPI ONNX</Text>
          </View>
          <FlatWaveform tone={offlineError ? 'challenge' : 'calm'} height={64} />
        </View>

        {/* Compact Call Summary Ledger */}
        <View style={styles.summarySection}>
          <Text style={styles.metaLabel}>Recorded summary</Text>
          <View style={styles.ledgerRow}>
            <View style={[styles.ledgerCell, styles.ledgerCellLeft]}>
              <Text style={styles.ledgerValue}>
                {stats ? stats.total : '—'}
              </Text>
              <Text style={styles.ledgerLabel}>Screened</Text>
            </View>
            <View style={[styles.ledgerCell, styles.ledgerCellMid]}>
              <Text style={[styles.ledgerValue, { color: colors.secondary }]}>
                {stats ? stats.uncertain : '—'}
              </Text>
              <Text style={styles.ledgerLabel}>Challenged</Text>
            </View>
            <View style={[styles.ledgerCell, styles.ledgerCellRight]}>
              <Text style={[styles.ledgerValue, { color: colors.tertiary }]}>
                {stats ? stats.ai_detected : '—'}
              </Text>
              <Text style={styles.ledgerLabel}>Intervened</Text>
            </View>
          </View>

          <View style={styles.actions}>
            <Pressable
              accessibilityRole="button"
              onPress={() => router.push('/(tabs)/analyze')}
              style={styles.primaryBtn}
            >
              <Text style={styles.primaryBtnText}>Analyze audio file</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={() => router.push('/(tabs)/monitor')}
              style={styles.secondaryBtn}
            >
              <Text style={styles.secondaryBtnText}>Open live monitor</Text>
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
    gap: spacing.xxl,
  },
  heroSection: {
    gap: spacing.md,
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.sm,
  },
  statusDot: {
    width: 8,
    height: 8,
    borderRadius: radius.full,
  },
  statusText: {
    ...typography.labelMd,
  },
  displayTitle: {
    ...typography.display,
    color: colors.onSurface,
  },
  bodyCopy: {
    ...typography.bodyLg,
    color: colors.onSurfaceVariant,
  },
  offlineNotice: {
    marginTop: spacing.sm,
    paddingVertical: spacing.md,
    borderTopWidth: 1,
    borderBottomWidth: 1,
    borderColor: colors.outlineVariant,
    gap: spacing.xs,
  },
  offlineText: {
    ...typography.monoSm,
    color: colors.error,
  },
  offlineRetry: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  waveSection: {
    paddingVertical: spacing.lg,
    borderTopWidth: 1,
    borderBottomWidth: 1,
    borderColor: colors.outlineVariant,
    gap: spacing.md,
  },
  waveMetaRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  metaLabel: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  metaMono: {
    ...typography.monoSm,
    color: colors.onSurfaceVariant,
    fontVariant: ['tabular-nums'],
  },
  summarySection: {
    gap: spacing.md,
  },
  ledgerRow: {
    flexDirection: 'row',
    borderTopWidth: 1,
    borderBottomWidth: 1,
    borderColor: colors.outlineVariant,
  },
  ledgerCell: {
    flex: 1,
    paddingVertical: spacing.lg,
    gap: spacing.xs,
  },
  ledgerCellLeft: {
    paddingRight: spacing.md,
    borderRightWidth: 1,
    borderRightColor: colors.outlineVariant,
  },
  ledgerCellMid: {
    paddingHorizontal: spacing.md,
    borderRightWidth: 1,
    borderRightColor: colors.outlineVariant,
  },
  ledgerCellRight: {
    paddingLeft: spacing.md,
  },
  ledgerValue: {
    ...typography.headlineLg,
    color: colors.onSurface,
    fontVariant: ['tabular-nums'],
  },
  ledgerLabel: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  actions: {
    marginTop: spacing.lg,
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
});
