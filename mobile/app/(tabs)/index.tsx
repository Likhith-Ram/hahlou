/**
 * app/(tabs)/index.tsx — Recents (Pixel Blue · Borderless Tonal Google Phone dialer).
 *
 * Features a Google Phone pill search bar with HahlouMark and user avatar
 * shortcut to Settings, compact tonal filter pills, calm offline notice with
 * retry, and borderless tonal call/scan rows with quiet inline risk pills.
 */

import { Redirect, useFocusEffect, useRouter } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import React, { useCallback, useMemo, useState } from 'react';
import {
  FlatList,
  Linking,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { HahlouMark } from '@/components/HahlouLogo';
import { radius, spacing } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
import {
  ApiError,
  checkHealth,
  getHistory,
  getMyScansV2,
  listTelecomSessionsV2,
  mapEntryToTier,
  tierLabel,
  type HistoryEntry,
  type InterventionTier,
  type ScanHistoryItemV2,
  type TelephonySessionReadV2,
} from '@/services/api';

type FilterKind = 'all' | 'calls' | 'scans' | 'flagged';

interface FeedItem {
  id: string;
  kind: 'call' | 'scan';
  title: string;
  subtitle: string;
  phone?: string;
  timestampMs: number;
  timestampLabel: string;
  score: number;
  tier: InterventionTier;
  verdict: string;
  sessionId?: string;
}

const AVATAR_TINTS_LIGHT = [
  { bg: '#D3E3FD', fg: '#041E49' },
  { bg: '#C4EED0', fg: '#072711' },
  { bg: '#FDE293', fg: '#3F2E00' },
  { bg: '#FAD2CF', fg: '#410E0B' },
  { bg: '#E9DDFF', fg: '#21005D' },
  { bg: '#C2E7FF', fg: '#001D35' },
];

const AVATAR_TINTS_DARK = [
  { bg: '#004A77', fg: '#C2E7FF' },
  { bg: '#0F5223', fg: '#C4EED0' },
  { bg: '#5C4200', fg: '#FDE293' },
  { bg: '#601410', fg: '#F2B8B5' },
  { bg: '#4A3474', fg: '#E9DDFF' },
  { bg: '#004A61', fg: '#A8E0F4' },
];

function getAvatarTint(seed: string, isDark: boolean) {
  let hash = 0;
  for (let i = 0; i < seed.length; i++) {
    hash = (hash * 31 + seed.charCodeAt(i)) | 0;
  }
  const palette = isDark ? AVATAR_TINTS_DARK : AVATAR_TINTS_LIGHT;
  return palette[Math.abs(hash) % palette.length];
}

function getInitials(label: string): string {
  const cleaned = label.trim();
  if (!cleaned) return '#';
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

function formatDayTime(d: Date): string {
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  const isToday =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (isToday) return `Today, ${time}`;
  return `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${time}`;
}

export default function RecentsScreen() {
  const router = useRouter();
  const {
    colors,
    resolvedTheme,
    hasSeenOnboarding,
    callSessions,
    user,
    isAuthenticatedV2,
  } = useApp();
  const isDark = resolvedTheme === 'dark';

  const warnBg = isDark ? '#3A2E14' : '#FEF7E0';
  const warnFg = isDark ? '#FDE293' : '#8A5A00';
  const dangerBg = isDark ? '#411818' : '#FCE8E6';
  const dangerFg = isDark ? '#F2B8B5' : '#B3261E';

  const [scans, setScans] = useState<HistoryEntry[]>([]);
  const [v2Scans, setV2Scans] = useState<ScanHistoryItemV2[]>([]);
  const [v2Sessions, setV2Sessions] = useState<TelephonySessionReadV2[]>([]);
  const [offline, setOffline] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<FilterKind>('all');
  const [query, setQuery] = useState('');

  const loadFeed = useCallback(async () => {
    try {
      const healthRes = await checkHealth().catch(() => null);
      if (!healthRes) {
        setOffline(true);
        setHistoryError(null);
        return;
      }
      setOffline(false);

      if (isAuthenticatedV2) {
        const [scansRes, sessionsRes] = await Promise.allSettled([
          getMyScansV2(50),
          listTelecomSessionsV2(30, 0),
        ]);
        if (scansRes.status === 'fulfilled') {
          setV2Scans(scansRes.value.items);
          setScans([]);
          setHistoryError(null);
        } else {
          const err = scansRes.reason;
          setHistoryError(
            err instanceof ApiError ? err.detail : 'Could not load scan history.',
          );
        }
        if (sessionsRes.status === 'fulfilled') {
          setV2Sessions(sessionsRes.value);
        }
        return;
      }

      const histResult = await getHistory(50, 0).then(
        (val) => ({ status: 'fulfilled' as const, value: val }),
        (reason) => ({ status: 'rejected' as const, reason }),
      );
      if (histResult.status === 'fulfilled') {
        setScans(histResult.value.entries);
        setV2Scans([]);
        setV2Sessions([]);
        setHistoryError(null);
      } else {
        const err = histResult.reason;
        const detail =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : 'Could not load scan history.';
        setHistoryError(detail);
      }
    } finally {
      setRefreshing(false);
    }
  }, [isAuthenticatedV2]);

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
      const dayTime = formatDayTime(d);
      const suffix = c.transcript.trim() ? 'Transcript' : 'Protected';
      return {
        id: `call-${c.id}`,
        kind: 'call',
        title: c.calleeName || c.calleeNumber || 'Protected call',
        subtitle: dayTime ? `${dayTime} · ${suffix}` : suffix,
        phone: c.calleeNumber || undefined,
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
      const dayLabel =
        d && !Number.isNaN(d.getTime())
          ? d.toLocaleDateString([], { month: 'short', day: 'numeric' })
          : '';
      return {
        id: `scan-${e.id}`,
        kind: 'scan',
        title: e.filename || 'Audio clip',
        subtitle: dayLabel ? `${dayLabel} · Audio scan` : 'Audio scan',
        timestampMs: d && !Number.isNaN(d.getTime()) ? d.getTime() : 0,
        timestampLabel: dayLabel,
        score: Math.round(e.confidence_pct),
        tier,
        verdict: e.risk_band || e.verdict,
      };
    });

    const fromV2Sessions: FeedItem[] = v2Sessions.map((s) => {
      const d = s.started_at ? new Date(s.started_at) : null;
      const dayTime = d ? formatDayTime(d) : '';
      const status = s.session_status.toLowerCase();
      const tier: InterventionTier =
        status === 'terminated'
          ? 'INTERVENE'
          : status === 'challenged'
            ? 'CHALLENGE'
            : 'MONITOR';
      return {
        id: `tele-${s.id}`,
        kind: 'call',
        title: s.claimed_identity || s.caller_phone || 'Screened call',
        subtitle: dayTime ? `${dayTime} · ${s.session_status}` : s.session_status,
        phone: s.caller_phone || undefined,
        timestampMs: d && !Number.isNaN(d.getTime()) ? d.getTime() : 0,
        timestampLabel:
          d && !Number.isNaN(d.getTime())
            ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
            : '',
        score: status === 'terminated' ? 85 : status === 'challenged' ? 55 : 15,
        tier,
        verdict: `Session ${s.session_status}`,
      };
    });

    const fromV2Scans: FeedItem[] = v2Scans.map((s) => {
      const d = s.scanned_at ? new Date(s.scanned_at) : null;
      const score = Math.round(s.impersonation_risk_score);
      const v = s.verdict.toLowerCase();
      const tier: InterventionTier =
        v === 'synthetic_clone' || score >= 80
          ? 'INTERVENE'
          : v === 'suspicious' || score >= 40
            ? 'CHALLENGE'
            : 'MONITOR';
      const dayLabel =
        d && !Number.isNaN(d.getTime())
          ? d.toLocaleDateString([], { month: 'short', day: 'numeric' })
          : '';
      return {
        id: `v2scan-${s.id}`,
        kind: 'scan',
        title: `scan_${s.id.slice(0, 8)}`,
        subtitle: dayLabel ? `${dayLabel} · ${s.language || 'Audio scan'}` : 'Audio scan',
        timestampMs: d && !Number.isNaN(d.getTime()) ? d.getTime() : 0,
        timestampLabel: dayLabel,
        score,
        tier,
        verdict: s.verdict,
      };
    });

    const merged = [...fromCalls, ...fromV2Sessions, ...fromV2Scans, ...fromScans].sort(
      (a, b) => b.timestampMs - a.timestampMs,
    );

    const q = query.trim().toLowerCase();

    return merged.filter((item) => {
      if (filter === 'calls' && item.kind !== 'call') return false;
      if (filter === 'scans' && item.kind !== 'scan') return false;
      if (filter === 'flagged' && item.tier !== 'INTERVENE' && item.tier !== 'CHALLENGE') {
        return false;
      }
      if (!q) return true;
      return (
        item.title.toLowerCase().includes(q) ||
        item.subtitle.toLowerCase().includes(q) ||
        (item.phone && item.phone.toLowerCase().includes(q)) ||
        item.verdict.toLowerCase().includes(q)
      );
    });
  }, [callSessions, v2Sessions, v2Scans, scans, filter, query]);

  if (!hasSeenOnboarding) {
    return <Redirect href="/onboarding" />;
  }

  const userInitials = user?.name ? getInitials(user.name) : 'U';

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
        ItemSeparatorComponent={() => <View style={styles.separator} />}
        ListHeaderComponent={
          <View style={styles.headerStack}>
            {/* Google Phone Pill Search Bar */}
            <View
              style={[
                styles.searchBar,
                { backgroundColor: colors.surfaceContainer },
              ]}
            >
              <View style={styles.brandSlot}>
                <HahlouMark size={20} />
              </View>
              <TextInput
                value={query}
                onChangeText={setQuery}
                placeholder="Search contacts & calls"
                placeholderTextColor={colors.onSurfaceVariant}
                accessibilityLabel="Search contacts and calls"
                returnKeyType="search"
                style={[styles.searchInput, { color: colors.onSurface }]}
              />
              {query.length > 0 ? (
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel="Clear search"
                  onPress={() => setQuery('')}
                  style={styles.clearBtn}
                >
                  <SymbolView
                    name={{ ios: 'xmark.circle.fill', android: 'close', web: 'close' }}
                    tintColor={colors.onSurfaceVariant}
                    size={18}
                  />
                </Pressable>
              ) : null}
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Open settings"
                onPress={() => router.push('/(tabs)/settings')}
                style={[
                  styles.avatarBtn,
                  { backgroundColor: colors.primaryContainer },
                ]}
              >
                <Text style={[styles.avatarBtnText, { color: colors.primary }]}>
                  {userInitials}
                </Text>
              </Pressable>
            </View>

            {/* Quiet Compact Filter Pills */}
            <View style={styles.filterRow}>
              {([
                ['all', 'All'],
                ['calls', 'Calls'],
                ['scans', 'Scans'],
                ['flagged', 'Flagged'],
              ] as const).map(([key, label]) => {
                const active = filter === key;
                return (
                  <Pressable
                    key={key}
                    accessibilityRole="button"
                    accessibilityState={{ selected: active }}
                    onPress={() => setFilter(key)}
                    style={[
                      styles.filterPill,
                      {
                        backgroundColor: active
                          ? colors.primaryContainer
                          : colors.surfaceLow,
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

            {/* Calm Compact Offline Notice */}
            {offline ? (
              <View
                style={[
                  styles.offlineNotice,
                  { backgroundColor: colors.surfaceContainer },
                ]}
              >
                <Text
                  style={[styles.offlineText, { color: colors.onSurfaceVariant }]}
                  numberOfLines={1}
                >
                  Offline mode · showing saved history
                </Text>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => {
                    setRefreshing(true);
                    loadFeed();
                  }}
                  style={[
                    styles.retryPill,
                    { backgroundColor: colors.surfaceLow },
                  ]}
                >
                  <Text style={[styles.retryText, { color: colors.primary }]}>
                    Retry
                  </Text>
                </Pressable>
              </View>
            ) : historyError ? (
              <View
                accessibilityLiveRegion="polite"
                style={[
                  styles.offlineNotice,
                  { backgroundColor: dangerBg },
                ]}
              >
                <Text
                  style={[styles.offlineText, { color: dangerFg }]}
                  numberOfLines={2}
                >
                  {`History error · ${historyError}`}
                </Text>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => {
                    setRefreshing(true);
                    loadFeed();
                  }}
                  style={[
                    styles.retryPill,
                    { backgroundColor: colors.surfaceLow },
                  ]}
                >
                  <Text style={[styles.retryText, { color: colors.primary }]}>
                    Retry
                  </Text>
                </Pressable>
              </View>
            ) : null}

            <Text style={[styles.sectionLabel, { color: colors.onSurfaceVariant }]}>
              Recent
            </Text>
          </View>
        }
        renderItem={({ item }) => {
          const isDanger = item.tier === 'INTERVENE';
          const isWarn = item.tier === 'CHALLENGE';
          const showFlag = isDanger || isWarn;
          const flagBg = isDanger ? dangerBg : warnBg;
          const flagFg = isDanger ? dangerFg : warnFg;
          const flagText = isDanger
            ? `Likely AI · ${item.score}`
            : `Check · ${item.score}`;
          const tint = getAvatarTint(item.title, isDark);

          return (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={`${item.title}, ${tierLabel(item.tier)}, score ${item.score}`}
              onPress={() => openItem(item)}
              style={({ pressed }) => [
                styles.row,
                {
                  backgroundColor: pressed
                    ? colors.surfaceContainer
                    : colors.surfaceLow,
                },
              ]}
            >
              <View
                style={[
                  styles.rowAvatar,
                  {
                    backgroundColor:
                      item.kind === 'scan' ? colors.primaryContainer : tint.bg,
                  },
                ]}
              >
                {item.kind === 'call' ? (
                  <Text style={[styles.rowAvatarText, { color: tint.fg }]}>
                    {getInitials(item.title)}
                  </Text>
                ) : (
                  <SymbolView
                    name={{ ios: 'waveform', android: 'graphic_eq', web: 'graphic_eq' }}
                    tintColor={colors.primary}
                    size={18}
                  />
                )}
              </View>

              <View style={styles.rowCenter}>
                <Text
                  style={[styles.rowTitle, { color: colors.onSurface }]}
                  numberOfLines={1}
                >
                  {item.title}
                </Text>
                <View style={styles.metaRow}>
                  <Text
                    style={[styles.rowSub, { color: colors.onSurfaceVariant }]}
                    numberOfLines={1}
                  >
                    {item.subtitle}
                  </Text>
                  {showFlag ? (
                    <View style={[styles.flagPill, { backgroundColor: flagBg }]}>
                      <Text style={[styles.flagText, { color: flagFg }]}>
                        {flagText}
                      </Text>
                    </View>
                  ) : null}
                </View>
              </View>

              <Pressable
                accessibilityRole="button"
                accessibilityLabel={
                  item.phone ? `Call ${item.title}` : `Open details for ${item.title}`
                }
                hitSlop={8}
                onPress={() => {
                  if (item.phone) {
                    Linking.openURL(`tel:${item.phone}`).catch(() => {});
                  } else {
                    openItem(item);
                  }
                }}
                style={({ pressed }) => [
                  styles.callActionBtn,
                  {
                    backgroundColor: pressed
                      ? colors.primaryContainer
                      : 'transparent',
                  },
                ]}
              >
                <SymbolView
                  name={
                    item.phone
                      ? { ios: 'phone.fill', android: 'call', web: 'call' }
                      : { ios: 'chevron.right', android: 'chevron_right', web: 'chevron_right' }
                  }
                  tintColor={colors.onSurfaceVariant}
                  size={item.phone ? 19 : 18}
                />
              </Pressable>
            </Pressable>
          );
        }}
        ListEmptyComponent={
          <View
            style={[
              styles.emptyCard,
              { backgroundColor: colors.surfaceLow },
            ]}
          >
            <Text style={[styles.emptyTitle, { color: colors.onSurface }]}>
              {query.trim() ? 'No matching results' : 'No recent calls or scans'}
            </Text>
            <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
              {query.trim()
                ? 'Try searching by a different name, number, or keyword.'
                : 'Make a call from Keypad or scan a clip to see activity here.'}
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
    paddingHorizontal: 16,
    paddingTop: 10,
    paddingBottom: 10,
    gap: 12,
  },
  searchBar: {
    flexDirection: 'row',
    alignItems: 'center',
    height: 52,
    borderRadius: 28,
    paddingLeft: 16,
    paddingRight: 8,
    gap: 10,
  },
  brandSlot: {
    alignItems: 'center',
    justifyContent: 'center',
    width: 24,
  },
  searchInput: {
    flex: 1,
    fontSize: 16,
    fontWeight: '400',
    paddingVertical: 8,
  },
  clearBtn: {
    padding: 6,
  },
  avatarBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarBtnText: {
    fontSize: 13,
    fontWeight: '700',
    letterSpacing: 0.3,
  },
  filterRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  filterPill: {
    minHeight: 40,
    paddingHorizontal: 16,
    borderRadius: radius.full,
    alignItems: 'center',
    justifyContent: 'center',
  },
  filterText: {
    fontSize: 13,
    fontWeight: '600',
  },
  offlineNotice: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    borderRadius: 16,
    paddingLeft: 14,
    paddingRight: 8,
    paddingVertical: 8,
    gap: 10,
  },
  offlineText: {
    fontSize: 13,
    fontWeight: '500',
    flex: 1,
  },
  retryPill: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.full,
  },
  retryText: {
    fontSize: 12,
    fontWeight: '600',
  },
  sectionLabel: {
    fontSize: 13,
    fontWeight: '600',
    paddingHorizontal: 4,
    paddingTop: 2,
  },
  separator: {
    height: 8,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    marginHorizontal: 16,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: 16,
    gap: 12,
  },
  rowAvatar: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  rowAvatarText: {
    fontSize: 15,
    fontWeight: '700',
    letterSpacing: 0.3,
  },
  rowCenter: {
    flex: 1,
    gap: 3,
  },
  rowTitle: {
    fontSize: 16,
    fontWeight: '500',
  },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: 6,
  },
  rowSub: {
    fontSize: 13,
    flexShrink: 1,
  },
  flagPill: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: radius.full,
  },
  flagText: {
    fontSize: 11,
    fontWeight: '600',
    fontVariant: ['tabular-nums'],
  },
  callActionBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  emptyCard: {
    marginHorizontal: 16,
    marginTop: 8,
    borderRadius: 20,
    padding: 24,
    gap: 6,
    alignItems: 'center',
  },
  emptyTitle: {
    fontSize: 16,
    fontWeight: '600',
    textAlign: 'center',
  },
  emptyBody: {
    fontSize: 14,
    textAlign: 'center',
    lineHeight: 20,
  },
});
