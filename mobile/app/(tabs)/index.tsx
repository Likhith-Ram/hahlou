/**
 * app/(tabs)/index.tsx — Recents (Google Phone–style call log + Hahlou scans).
 *
 * Shows onboarding once on first launch, live shield status strip with exact
 * backend URL & retry, quick actions, and a linear filterable feed combining
 * post-call sessions and backend audio scans.
 */

import { Redirect, useFocusEffect, useRouter } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import React, { useCallback, useMemo, useState } from 'react';
import {
  FlatList,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
import {
  ApiError,
  checkHealth,
  getApiBaseUrl,
  getHistory,
  mapEntryToTier,
  tierLabel,
  type HealthResponse,
  type HistoryEntry,
  type InterventionTier,
} from '@/services/api';

type FilterKind = 'all' | 'risk' | 'calls' | 'scans';

interface FeedItem {
  id: string;
  kind: 'call' | 'scan';
  title: string;
  subtitle: string;
  timestampMs: number;
  timestampLabel: string;
  score: number;
  tier: InterventionTier;
  verdict: string;
  sessionId?: string;
}

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export default function RecentsScreen() {
  const router = useRouter();
  const { colors, hasSeenOnboarding, callSessions, user } = useApp();

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [scans, setScans] = useState<HistoryEntry[]>([]);
  const [offlineError, setOfflineError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<FilterKind>('all');

  const loadFeed = useCallback(async () => {
    try {
      const [h, hist] = await Promise.all([
        checkHealth(),
        getHistory(50, 0).catch(() => null),
      ]);
      setHealth(h);
      setScans(hist?.entries ?? []);
      setOfflineError(null);
    } catch (err: any) {
      setHealth(null);
      setOfflineError(
        err instanceof ApiError
          ? err.detail
          : `Backend unreachable at ${getApiBaseUrl()}`,
      );
    } finally {
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      if (hasSeenOnboarding) {
        loadFeed();
      }
    }, [hasSeenOnboarding, loadFeed]),
  );

  const feedItems = useMemo<FeedItem[]>(() => {
    const fromCalls: FeedItem[] = callSessions.map((c) => {
      const d = new Date(c.startedAt);
      return {
        id: `call-${c.id}`,
        kind: 'call',
        title: c.calleeName || c.calleeNumber || 'Protected call',
        subtitle: `Protected call · ${formatDuration(c.durationS)}${c.transcript.trim() ? ' · Transcript' : ''}`,
        timestampMs: Number.isNaN(d.getTime()) ? 0 : d.getTime(),
        timestampLabel: Number.isNaN(d.getTime())
          ? ''
          : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        score: c.score,
        tier: c.tier,
        verdict: c.alertTitle,
        sessionId: c.id,
      };
    });

    const fromScans: FeedItem[] = scans.map((e) => {
      const d = e.timestamp ? new Date(e.timestamp) : null;
      const tier = mapEntryToTier(e);
      return {
        id: `scan-${e.id}`,
        kind: 'scan',
        title: e.filename || 'Audio clip',
        subtitle: `Audio scan · ${e.verdict}`,
        timestampMs: d && !Number.isNaN(d.getTime()) ? d.getTime() : 0,
        timestampLabel:
          d && !Number.isNaN(d.getTime())
            ? d.toLocaleDateString([], { month: 'short', day: 'numeric' })
            : '',
        score: Math.round(e.confidence_pct),
        tier,
        verdict: e.risk_band || e.verdict,
      };
    });

    const merged = [...fromCalls, ...fromScans].sort(
      (a, b) => b.timestampMs - a.timestampMs,
    );

    if (filter === 'risk') {
      return merged.filter((x) => x.tier === 'INTERVENE' || x.tier === 'CHALLENGE');
    }
    if (filter === 'calls') {
      return merged.filter((x) => x.kind === 'call');
    }
    if (filter === 'scans') {
      return merged.filter((x) => x.kind === 'scan');
    }
    return merged;
  }, [callSessions, scans, filter]);

  if (!hasSeenOnboarding) {
    return <Redirect href="/onboarding" />;
  }

  const isHealthy = health?.status === 'healthy' && health.model_loaded;
  const statusColor = offlineError
    ? colors.error
    : isHealthy
      ? colors.primary
      : colors.secondary;
  const statusText = offlineError
    ? 'Engine offline'
    : !health
      ? 'Checking engine…'
      : isHealthy
        ? 'Shield ready · model loaded'
        : 'Model unavailable';

  const tierAccent = (tier: InterventionTier) =>
    tier === 'INTERVENE'
      ? colors.tertiary
      : tier === 'CHALLENGE'
        ? colors.secondary
        : colors.primary;

  const openItem = (item: FeedItem) => {
    router.push({
      pathname: '/call-detail',
      params: item.sessionId
        ? { sessionId: item.sessionId }
        : {
            title: item.title,
            subtitle: item.subtitle,
            score: String(item.score),
            tier: item.tier,
            verdict: item.verdict,
            timestamp: item.timestampLabel,
          },
    });
  };

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <EditorialHeader
        title="Recents"
        rightText={user?.name ? user.name.split(' ')[0] : 'Guest'}
      />

      <FlatList
        data={feedItems}
        keyExtractor={(item) => item.id}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => {
              setRefreshing(true);
              loadFeed();
            }}
            tintColor={colors.primary}
          />
        }
        contentContainerStyle={styles.listContent}
        ListHeaderComponent={
          <View style={styles.headerStack}>
            {/* Shield status strip */}
            <Pressable
              accessibilityRole="button"
              onPress={() => {
                if (offlineError) {
                  setRefreshing(true);
                  loadFeed();
                } else {
                  router.push('/(tabs)/settings');
                }
              }}
              style={[
                styles.statusCard,
                {
                  backgroundColor: colors.surfaceLow,
                  borderColor: colors.outlineVariant,
                },
              ]}
            >
              <View style={styles.statusRow}>
                <View style={[styles.dot, { backgroundColor: statusColor }]} />
                <Text style={[styles.statusLabel, { color: statusColor }]}>
                  {statusText}
                </Text>
                <Text style={[styles.statusAction, { color: colors.onSurfaceVariant }]}>
                  {offlineError ? 'Tap to retry' : 'Server'}
                </Text>
              </View>
              {offlineError ? (
                <Text
                  style={[styles.errorLine, { color: colors.error }]}
                  numberOfLines={2}
                >
                  {offlineError}
                </Text>
              ) : (
                <Text style={[styles.statusSub, { color: colors.onSurfaceVariant }]}>
                  {getApiBaseUrl()}
                </Text>
              )}
            </Pressable>

            {/* Quick Actions */}
            <View style={styles.quickRow}>
              <Pressable
                accessibilityRole="button"
                onPress={() => router.push('/(tabs)/monitor')}
                style={[styles.quickPrimary, { backgroundColor: colors.primary }]}
              >
                <SymbolView
                  name={{ ios: 'phone.badge.checkmark', android: 'security', web: 'security' }}
                  tintColor={colors.onPrimary}
                  size={16}
                />
                <Text style={[styles.quickPrimaryText, { color: colors.onPrimary }]}>
                  Protected call
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => router.push('/(tabs)/analyze')}
                style={[
                  styles.quickSecondary,
                  {
                    borderColor: colors.outlineVariant,
                    backgroundColor: colors.surfaceLowest,
                  },
                ]}
              >
                <SymbolView
                  name={{ ios: 'waveform', android: 'graphic_eq', web: 'graphic_eq' }}
                  tintColor={colors.onSurface}
                  size={16}
                />
                <Text style={[styles.quickSecondaryText, { color: colors.onSurface }]}>
                  Scan audio
                </Text>
              </Pressable>
            </View>

            {/* Filter Pills */}
            <View style={styles.filterRow}>
              {([
                ['all', 'All'],
                ['calls', 'Calls'],
                ['scans', 'Scans'],
                ['risk', 'High risk'],
              ] as const).map(([key, label]) => {
                const active = filter === key;
                return (
                  <Pressable
                    key={key}
                    accessibilityRole="button"
                    onPress={() => setFilter(key)}
                    style={[
                      styles.filterPill,
                      {
                        borderColor: active ? colors.primary : colors.outlineVariant,
                        backgroundColor: active
                          ? colors.surfaceContainer
                          : 'transparent',
                      },
                    ]}
                  >
                    <Text
                      style={[
                        styles.filterText,
                        { color: active ? colors.primary : colors.onSurfaceVariant },
                      ]}
                    >
                      {label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
          </View>
        }
        renderItem={({ item }) => {
          const accent = tierAccent(item.tier);
          return (
            <Pressable
              accessibilityRole="button"
              onPress={() => openItem(item)}
              style={[
                styles.row,
                { borderBottomColor: colors.outlineVariant },
              ]}
            >
              <View
                style={[
                  styles.iconCircle,
                  {
                    backgroundColor: colors.surfaceLow,
                    borderColor: colors.outlineVariant,
                  },
                ]}
              >
                <SymbolView
                  name={
                    item.kind === 'call'
                      ? { ios: 'phone.fill', android: 'call', web: 'call' }
                      : { ios: 'waveform', android: 'graphic_eq', web: 'graphic_eq' }
                  }
                  tintColor={accent}
                  size={16}
                />
              </View>

              <View style={styles.rowCenter}>
                <Text
                  style={[styles.rowTitle, { color: colors.onSurface }]}
                  numberOfLines={1}
                >
                  {item.title}
                </Text>
                <Text
                  style={[styles.rowSub, { color: colors.onSurfaceVariant }]}
                  numberOfLines={1}
                >
                  {item.subtitle}
                </Text>
              </View>

              <View style={styles.rowRight}>
                <Text style={[styles.rowTime, { color: colors.onSurfaceVariant }]}>
                  {item.timestampLabel}
                </Text>
                <Text style={[styles.rowTier, { color: accent }]}>
                  {tierLabel(item.tier)} · {item.score}
                </Text>
              </View>
            </Pressable>
          );
        }}
        ListEmptyComponent={
          <View style={styles.emptyBox}>
            <Text style={[styles.emptyTitle, { color: colors.onSurface }]}>
              No recent activity yet
            </Text>
            <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
              Start a protected call from Keypad or scan an audio file to see
              reports, transcripts, and risk scores here.
            </Text>
          </View>
        }
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  listContent: {
    paddingBottom: spacing.xxxl,
  },
  headerStack: {
    paddingHorizontal: spacing.pageX,
    paddingTop: spacing.lg,
    paddingBottom: spacing.sm,
    gap: spacing.md,
  },
  statusCard: {
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.md,
    gap: spacing.xs,
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.sm,
  },
  dot: {
    width: 8,
    height: 8,
    borderRadius: radius.full,
  },
  statusLabel: {
    ...typography.labelLg,
    flex: 1,
  },
  statusAction: {
    ...typography.labelSm,
  },
  statusSub: {
    ...typography.monoSm,
  },
  errorLine: {
    ...typography.monoSm,
  },
  quickRow: {
    flexDirection: 'row',
    gap: spacing.md,
  },
  quickPrimary: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing.sm,
    paddingVertical: spacing.md,
    borderRadius: radius.sm,
  },
  quickPrimaryText: {
    ...typography.labelLg,
  },
  quickSecondary: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing.sm,
    paddingVertical: spacing.md,
    borderRadius: radius.sm,
    borderWidth: 1,
  },
  quickSecondaryText: {
    ...typography.labelLg,
  },
  filterRow: {
    flexDirection: 'row',
    gap: spacing.sm,
    paddingTop: spacing.xs,
  },
  filterPill: {
    paddingHorizontal: spacing.md,
    paddingVertical: 6,
    borderRadius: radius.full,
    borderWidth: 1,
  },
  filterText: {
    ...typography.labelMd,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.md,
    borderBottomWidth: 1,
    gap: spacing.md,
  },
  iconCircle: {
    width: 36,
    height: 36,
    borderRadius: radius.full,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  rowCenter: {
    flex: 1,
    gap: 2,
  },
  rowTitle: {
    ...typography.titleMd,
  },
  rowSub: {
    ...typography.bodyMd,
  },
  rowRight: {
    alignItems: 'flex-end',
    gap: 2,
  },
  rowTime: {
    ...typography.labelSm,
  },
  rowTier: {
    ...typography.monoSm,
    fontVariant: ['tabular-nums'],
  },
  emptyBox: {
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.xxl,
    gap: spacing.xs,
  },
  emptyTitle: {
    ...typography.titleMd,
  },
  emptyBody: {
    ...typography.bodyMd,
  },
});
