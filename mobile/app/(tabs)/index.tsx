import React, { useCallback, useState } from 'react';
import {
  ActivityIndicator,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
  Pressable,
} from 'react-native';
import Animated, { FadeInDown } from 'react-native-reanimated';
import { useFocusEffect, router } from 'expo-router';
import { SymbolView } from 'expo-symbols';

import { MetricCard } from '@/components/MetricCard';
import { StatusDot } from '@/components/StatusDot';
import {
  brand,
  radius,
  risk,
  spacing,
  surface,
  text as textColors,
} from '@/constants/Colors';
import { checkHealth, getStats, getHistory, type HealthResponse, type HistoryStats, type HistoryEntry } from '@/services/api';

export default function HomeScreen() {
  const [stats, setStats] = useState<HistoryStats | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [recentHistory, setRecentHistory] = useState<HistoryEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchData = useCallback(async () => {
    try {
      setError(null);
      const [healthRes, statsRes, historyRes] = await Promise.all([
        checkHealth().catch(() => null),
        getStats().catch(() => null),
        getHistory(3, 0).catch(() => ({ total: 0, entries: [] })),
      ]);
      setHealth(healthRes);
      if (statsRes) setStats(statsRes.stats);
      if (historyRes) setRecentHistory(historyRes.entries);
      
      if (!healthRes && !statsRes) {
        throw new Error('Cannot reach server. Make sure the API is running.');
      }
    } catch (err: any) {
      setError(
        err.message?.includes('Network')
          ? 'Cannot reach server. Make sure the API is running.'
          : err.detail || err.message || 'Failed to load data',
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      if (!health) setLoading(true);
      fetchData();
    }, [fetchData, health]),
  );

  const onRefresh = () => {
    setRefreshing(true);
    fetchData();
  };

  if (loading && !refreshing) {
    return (
      <View style={styles.centered}>
        <ActivityIndicator size="large" color={brand.primary} />
        <Text style={styles.loadingText}>Connecting to VaniGuard…</Text>
      </View>
    );
  }

  const ActionCard = ({ title, desc, icon, route, color }: any) => (
    <Pressable
      style={({ pressed }) => [
        styles.actionCard,
        { opacity: pressed ? 0.8 : 1 }
      ]}
      onPress={() => router.push(route)}
    >
      <View style={[styles.actionIconContainer, { backgroundColor: color + '20' }]}>
        <SymbolView name={icon} tintColor={color} size={28} />
      </View>
      <Text style={styles.actionTitle}>{title}</Text>
      <Text style={styles.actionDesc}>{desc}</Text>
    </Pressable>
  );

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={brand.primary} />
      }
    >
      {/* Header / Status */}
      <Animated.View entering={FadeInDown.duration(400)} style={styles.header}>
        <View style={styles.headerTop}>
          <Text style={styles.greeting}>VaniGuard System</Text>
          <StatusDot
            isOnline={health?.status === 'healthy'}
            label={health?.status === 'healthy' ? 'Online' : 'Degraded'}
          />
        </View>
        <Text style={styles.subtitle}>
          AI Voice-Clone Detection is {health?.model_loaded ? 'Active' : 'Unavailable'}
        </Text>
      </Animated.View>

      {/* Error Banner */}
      {error && (
        <Animated.View entering={FadeInDown.duration(400).delay(100)} style={styles.errorBanner}>
          <SymbolView name={{ ios: 'exclamationmark.triangle.fill', android: 'warning', web: 'warning' } as any} tintColor="#FDBA74" size={20} />
          <Text style={styles.errorText}>{error}</Text>
        </Animated.View>
      )}

      {/* Primary Actions */}
      <Animated.View entering={FadeInDown.duration(400).delay(200)}>
        <Text style={styles.sectionTitle}>Quick Actions</Text>
        <View style={styles.actionGrid}>
          <ActionCard
            title="Analyze File"
            desc="Upload audio for deep scan"
            icon={{ ios: 'waveform.circle.fill', android: 'graphic_eq', web: 'graphic_eq' }}
            color={brand.primaryLight}
            route="/analyze"
          />
          <ActionCard
            title="Live Monitor"
            desc="Real-time mic analysis"
            icon={{ ios: 'shield.checkered', android: 'shield', web: 'shield' }}
            color={risk.low.border}
            route="/monitor"
          />
        </View>
      </Animated.View>

      {/* Overview Stats */}
      {stats && (
        <Animated.View entering={FadeInDown.duration(400).delay(300)}>
          <Text style={styles.sectionTitle}>System Overview</Text>
          <View style={styles.metricsRow}>
            <MetricCard label="Total Scans" value={stats.total} delay={0} />
            <MetricCard label="AI Detected" value={stats.ai_detected} delay={100} />
          </View>
          <View style={styles.metricsRow}>
            <MetricCard label="AI Rate" value={`${stats.ai_detection_rate}%`} delay={200} />
            <MetricCard label="Avg Confidence" value={`${stats.avg_confidence}%`} delay={300} />
          </View>
        </Animated.View>
      )}

      {/* Recent Activity */}
      <Animated.View entering={FadeInDown.duration(400).delay(400)}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitleStyle}>Recent Activity</Text>
          <Pressable onPress={() => router.push('/history')} hitSlop={10}>
            <Text style={styles.seeAllText}>See All</Text>
          </Pressable>
        </View>
        
        {recentHistory.length > 0 ? (
          <View style={styles.historyCard}>
            {recentHistory.map((item, index) => {
              const isHigh = item.risk_band.includes('HIGH');
              const isSuspicious = item.risk_band.includes('SUSPICIOUS');
              const isUncertain = item.risk_band.includes('UNCERTAIN');
              
              const bgColor = isHigh ? risk.high.bg : isSuspicious ? risk.suspicious.bg : isUncertain ? risk.uncertain.bg : risk.low.bg;
              const textColor = isHigh ? risk.high.text : isSuspicious ? risk.suspicious.text : isUncertain ? risk.uncertain.text : risk.low.text;

              return (
                <View 
                  key={item.id} 
                  style={[
                    styles.historyItem, 
                    index < recentHistory.length - 1 && styles.historyItemBorder
                  ]}
                >
                  <View style={styles.historyItemLeft}>
                    <Text style={styles.historyFilename} numberOfLines={1}>{item.filename}</Text>
                    <Text style={styles.historyTime}>{new Date(item.timestamp).toLocaleString()}</Text>
                  </View>
                  <View style={[styles.historyBadge, { backgroundColor: bgColor }]}>
                    <Text style={[styles.historyBadgeText, { color: textColor }]}>
                      {item.verdict === 'AI-Generated' ? 'AI' : item.verdict}
                    </Text>
                  </View>
                </View>
              );
            })}
          </View>
        ) : (
          <View style={styles.emptyCard}>
            <Text style={styles.emptyText}>No recent scans found.</Text>
          </View>
        )}
      </Animated.View>

      <View style={{ height: spacing.xl * 2 }} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: surface.background },
  content: { padding: spacing.md },
  centered: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: surface.background,
  },
  loadingText: {
    color: textColors.muted,
    marginTop: spacing.md,
    fontSize: 14,
  },
  
  // Header
  header: {
    marginBottom: spacing.lg,
  },
  headerTop: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  greeting: {
    fontSize: 28,
    fontWeight: '700',
    color: textColors.primary,
    letterSpacing: -0.5,
  },
  subtitle: {
    fontSize: 15,
    color: textColors.secondary,
    marginTop: spacing.xs,
  },

  // Error
  errorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#431407',
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: '#F97316',
    padding: spacing.md,
    marginBottom: spacing.lg,
    gap: spacing.sm,
  },
  errorText: { color: '#FDBA74', fontSize: 14, flex: 1 },

  // Sections
  sectionHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-end',
    marginBottom: spacing.sm,
    marginTop: spacing.md,
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: '700',
    color: textColors.primary,
    marginBottom: spacing.sm,
    marginTop: spacing.md,
  },
  sectionTitleStyle: {
    fontSize: 18,
    fontWeight: '700',
    color: textColors.primary,
  },
  seeAllText: {
    color: brand.primaryLight,
    fontSize: 14,
    fontWeight: '600',
    marginBottom: 2,
  },
  
  // Actions
  actionGrid: {
    flexDirection: 'row',
    gap: spacing.sm,
    marginBottom: spacing.sm,
  },
  actionCard: {
    flex: 1,
    backgroundColor: surface.card,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: surface.cardBorder,
    padding: spacing.md,
  },
  actionIconContainer: {
    width: 48,
    height: 48,
    borderRadius: 24,
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: spacing.sm,
  },
  actionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: textColors.primary,
    marginBottom: 4,
  },
  actionDesc: {
    fontSize: 13,
    color: textColors.secondary,
  },

  // Metrics
  metricsRow: {
    flexDirection: 'row',
    gap: spacing.sm,
    marginBottom: spacing.sm,
  },

  // History
  historyCard: {
    backgroundColor: surface.card,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: surface.cardBorder,
    overflow: 'hidden',
  },
  historyItem: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: spacing.md,
  },
  historyItemBorder: {
    borderBottomWidth: 1,
    borderBottomColor: surface.cardBorder,
  },
  historyItemLeft: {
    flex: 1,
    paddingRight: spacing.sm,
  },
  historyFilename: {
    fontSize: 15,
    fontWeight: '500',
    color: textColors.primary,
    marginBottom: 4,
  },
  historyTime: {
    fontSize: 12,
    color: textColors.muted,
  },
  historyBadge: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: radius.sm,
  },
  historyBadgeText: {
    fontSize: 12,
    fontWeight: '700',
    textTransform: 'uppercase',
  },
  emptyCard: {
    backgroundColor: surface.card,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: surface.cardBorder,
    padding: spacing.xl,
    alignItems: 'center',
  },
  emptyText: {
    color: textColors.secondary,
    fontSize: 14,
  },
});
