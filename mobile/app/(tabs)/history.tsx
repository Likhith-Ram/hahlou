/**
 * app/(tabs)/history.tsx — Call audit log matching Stitch History.html.
 *
 * Text-only filter tabs (All / Intervene / Challenge / Monitor), hairline-divided
 * two-line rows backed by GET /api/history, pull-to-refresh, and authenticated
 * DELETE /api/history.
 */

import { useFocusEffect } from 'expo-router';
import React, { useCallback, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader } from '@/components/EditorialChrome';
import { colors, spacing, typography } from '@/constants/Colors';
import {
  ApiError,
  clearHistory,
  getHistory,
  mapEntryToTier,
  tierLabel,
  type HistoryEntry,
  type InterventionTier,
} from '@/services/api';

type FilterKey = 'ALL' | InterventionTier;

const FILTER_TABS: Array<{ key: FilterKey; label: string }> = [
  { key: 'ALL', label: 'All' },
  { key: 'INTERVENE', label: 'Intervene' },
  { key: 'CHALLENGE', label: 'Challenge' },
  { key: 'MONITOR', label: 'Monitor' },
];

function formatTimestamp(iso: string | null): string {
  if (!iso) return 'Unknown time';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function tierScoreColor(tier: InterventionTier): string {
  if (tier === 'INTERVENE') return colors.tertiary;
  if (tier === 'CHALLENGE') return colors.secondary;
  return colors.primary;
}

export default function HistoryScreen() {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [filter, setFilter] = useState<FilterKey>('ALL');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    try {
      const data = await getHistory(100, 0);
      setEntries(data.entries);
      setError(null);
    } catch (err: any) {
      setError(
        err instanceof ApiError
          ? err.detail
          : 'Could not load history from the Hahlou backend.',
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      loadHistory();
    }, [loadHistory]),
  );

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    loadHistory();
  }, [loadHistory]);

  const handleClear = () => {
    Alert.alert(
      'Clear call audit log',
      'This deletes all stored scan records on the server.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Clear log',
          style: 'destructive',
          onPress: async () => {
            try {
              await clearHistory();
              setEntries([]);
              setError(null);
            } catch (err: any) {
              setError(
                err instanceof ApiError ? err.detail : 'Failed to clear log.',
              );
            }
          },
        },
      ],
    );
  };

  const filtered = useMemo(() => {
    if (filter === 'ALL') return entries;
    return entries.filter((item) => mapEntryToTier(item) === filter);
  }, [entries, filter]);

  return (
    <SafeAreaView style={styles.safeArea} edges={['top']}>
      <EditorialHeader />
      <View style={styles.container}>
        <View style={styles.titleRow}>
          <Text style={styles.headline}>Call audit log</Text>
          {entries.length > 0 ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Clear call audit log"
              onPress={handleClear}
            >
              <Text style={styles.clearLink}>Clear log</Text>
            </Pressable>
          ) : null}
        </View>

        {/* Text-only Filter Tabs */}
        <View style={styles.tabsRow} accessibilityRole="tablist">
          {FILTER_TABS.map((tab) => {
            const active = filter === tab.key;
            return (
              <Pressable
                key={tab.key}
                accessibilityRole="tab"
                accessibilityState={{ selected: active }}
                onPress={() => setFilter(tab.key)}
                style={[styles.tabItem, active && styles.tabItemActive]}
              >
                <Text style={[styles.tabLabel, active && styles.tabLabelActive]}>
                  {tab.label}
                </Text>
              </Pressable>
            );
          })}
        </View>

        {loading ? (
          <View style={styles.centered}>
            <ActivityIndicator color={colors.primary} />
          </View>
        ) : error ? (
          <View style={styles.centered}>
            <Text style={styles.errorText}>{error}</Text>
            <Pressable onPress={onRefresh} style={styles.retryBtn}>
              <Text style={styles.retryText}>Retry</Text>
            </Pressable>
          </View>
        ) : (
          <FlatList
            data={filtered}
            keyExtractor={(item) => item.id}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={onRefresh}
                tintColor={colors.primary}
              />
            }
            contentContainerStyle={filtered.length === 0 ? styles.emptyContainer : undefined}
            ListEmptyComponent={
              <Text style={styles.emptyText}>
                {entries.length === 0
                  ? 'No scans recorded yet. Analyze an audio file to populate this log.'
                  : `No ${filter.toLowerCase()} entries recorded.`}
              </Text>
            }
            renderItem={({ item }) => {
              const tier = mapEntryToTier(item);
              const score = Math.round(item.confidence_pct);
              return (
                <View style={styles.row}>
                  <View style={styles.rowLeft}>
                    <Text style={styles.rowTitle} numberOfLines={1}>
                      {item.filename}
                    </Text>
                    <Text style={styles.rowSubtitle} numberOfLines={1}>
                      {formatTimestamp(item.timestamp)} · {tierLabel(tier)}
                    </Text>
                  </View>
                  <Text
                    style={[
                      styles.rowScore,
                      { color: tierScoreColor(tier) },
                    ]}
                  >
                    {String(score).padStart(2, '0')}
                  </Text>
                </View>
              );
            }}
          />
        )}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: colors.background,
  },
  container: {
    flex: 1,
    paddingHorizontal: spacing.pageX,
    paddingTop: spacing.xl,
  },
  titleRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'baseline',
    marginBottom: spacing.lg,
  },
  headline: {
    ...typography.headlineLg,
    color: colors.onSurface,
  },
  clearLink: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  tabsRow: {
    flexDirection: 'row',
    gap: spacing.xl,
    borderBottomWidth: 1,
    borderBottomColor: colors.outlineVariant,
  },
  tabItem: {
    paddingBottom: spacing.md,
    borderBottomWidth: 2,
    borderBottomColor: 'transparent',
  },
  tabItemActive: {
    borderBottomColor: colors.primary,
  },
  tabLabel: {
    ...typography.labelLg,
    color: colors.onSurfaceVariant,
  },
  tabLabelActive: {
    color: colors.onSurface,
  },
  row: {
    paddingVertical: spacing.lg,
    borderBottomWidth: 1,
    borderBottomColor: colors.outlineVariant,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    gap: spacing.md,
  },
  rowLeft: {
    flex: 1,
    gap: spacing.xs,
  },
  rowTitle: {
    ...typography.titleMd,
    color: colors.onSurface,
  },
  rowSubtitle: {
    ...typography.labelMd,
    color: colors.onSurfaceVariant,
  },
  rowScore: {
    ...typography.monoMd,
    fontVariant: ['tabular-nums'],
  },
  centered: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing.md,
    paddingVertical: spacing.xxl,
  },
  emptyContainer: {
    flexGrow: 1,
    justifyContent: 'center',
  },
  emptyText: {
    ...typography.bodyMd,
    color: colors.onSurfaceVariant,
    textAlign: 'center',
  },
  errorText: {
    ...typography.bodyMd,
    color: colors.error,
    textAlign: 'center',
  },
  retryBtn: {
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.lg,
    borderWidth: 1,
    borderColor: colors.outlineVariant,
    borderRadius: 4,
  },
  retryText: {
    ...typography.labelMd,
    color: colors.onSurface,
  },
});
