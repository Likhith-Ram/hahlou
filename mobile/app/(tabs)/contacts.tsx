/**
 * app/(tabs)/contacts.tsx — Native device contacts list with search,
 * Trusted/Unknown toggle, Call (tel:), and Protected call check.
 */

import { useFocusEffect, useRouter } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import React, { useCallback, useMemo, useState } from 'react';
import {
  FlatList,
  Linking,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';
import { fetchDeviceContacts, type DeviceContact } from '@/services/contacts';

type FilterTab = 'all' | 'trusted';

export default function ContactsScreen() {
  const router = useRouter();
  const { colors, isTrustedPhone, toggleTrustedPhone } = useApp();

  const [contacts, setContacts] = useState<DeviceContact[]>([]);
  const [granted, setGranted] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterTab>('all');

  const load = useCallback(async (askPermission: boolean) => {
    setLoading(true);
    try {
      const res = await fetchDeviceContacts(askPermission);
      setGranted(res.granted);
      setContacts(res.contacts);
    } catch {
      setGranted(false);
    } finally {
      setLoading(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      load(false);
    }, [load]),
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return contacts.filter((c) => {
      if (filter === 'trusted' && !isTrustedPhone(c.phone)) return false;
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || c.phone.toLowerCase().includes(q);
    });
  }, [contacts, filter, isTrustedPhone, query]);

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <EditorialHeader
        title="Contacts"
        rightText={granted ? `${contacts.length} LOADED` : 'IMPORT'}
      />

      <View style={styles.controls}>
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="Search name or number"
          placeholderTextColor={colors.outline}
          style={[
            styles.searchInput,
            {
              color: colors.onSurface,
              borderColor: colors.outlineVariant,
              backgroundColor: colors.surfaceLowest,
            },
          ]}
        />
        <View style={styles.filterRow}>
          {([
            ['all', 'All'],
            ['trusted', 'Trusted'],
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

      {granted === false ? (
        <View style={styles.emptyWrap}>
          <View
            style={[
              styles.importCard,
              {
                backgroundColor: colors.surfaceLow,
                borderColor: colors.outlineVariant,
              },
            ]}
          >
            <Text style={[styles.emptyTitle, { color: colors.onSurface }]}>
              Import phone contacts
            </Text>
            <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
              {Platform.OS === 'web'
                ? 'Contacts import is available on Android and iOS devices.'
                : 'Allow native Contacts access to browse callers and mark trusted numbers locally. Truecaller history cannot be imported (no public API).'}
            </Text>
            {Platform.OS !== 'web' ? (
              <Pressable
                accessibilityRole="button"
                onPress={() => load(true)}
                style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
              >
                <Text style={[styles.primaryBtnText, { color: colors.onPrimary }]}>
                  {loading ? 'Loading…' : 'Allow contacts access'}
                </Text>
              </Pressable>
            ) : null}
          </View>
        </View>
      ) : (
        <FlatList
          data={filtered}
          keyExtractor={(item) => item.id}
          contentContainerStyle={styles.listContent}
          renderItem={({ item }) => {
            const trusted = isTrustedPhone(item.phone);
            const initial = (item.name[0] || '#').toUpperCase();
            return (
              <View
                style={[
                  styles.row,
                  { borderBottomColor: colors.outlineVariant },
                ]}
              >
                <View
                  style={[
                    styles.avatar,
                    {
                      backgroundColor: trusted
                        ? colors.primary
                        : colors.surfaceContainer,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.avatarText,
                      { color: trusted ? colors.onPrimary : colors.onSurface },
                    ]}
                  >
                    {initial}
                  </Text>
                </View>

                <View style={styles.rowBody}>
                  <Text
                    style={[styles.rowName, { color: colors.onSurface }]}
                    numberOfLines={1}
                  >
                    {item.name}
                  </Text>
                  <Text
                    style={[styles.rowPhone, { color: colors.onSurfaceVariant }]}
                    numberOfLines={1}
                  >
                    {item.phone}
                  </Text>
                </View>

                <Pressable
                  accessibilityRole="button"
                  onPress={() => toggleTrustedPhone(item.phone)}
                  style={[
                    styles.trustChip,
                    {
                      borderColor: trusted ? colors.primary : colors.outlineVariant,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.trustText,
                      { color: trusted ? colors.primary : colors.onSurfaceVariant },
                    ]}
                  >
                    {trusted ? 'Trusted' : 'Trust'}
                  </Text>
                </Pressable>

                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={`Protected call check for ${item.name}`}
                  onPress={() =>
                    router.push({
                      pathname: '/(tabs)/monitor',
                      params: { name: item.name, number: item.phone },
                    })
                  }
                  style={styles.iconBtn}
                >
                  <SymbolView
                    name={{ ios: 'shield.fill', android: 'security', web: 'security' }}
                    tintColor={colors.primary}
                    size={18}
                  />
                </Pressable>

                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={`Call ${item.name}`}
                  onPress={() => Linking.openURL(`tel:${item.phone}`).catch(() => {})}
                  style={styles.iconBtn}
                >
                  <SymbolView
                    name={{ ios: 'phone.fill', android: 'call', web: 'call' }}
                    tintColor={colors.onSurface}
                    size={18}
                  />
                </Pressable>
              </View>
            );
          }}
          ListEmptyComponent={
            <View style={styles.emptyWrap}>
              <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
                {loading ? 'Loading contacts…' : 'No matching contacts found.'}
              </Text>
            </View>
          }
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: { flex: 1 },
  controls: {
    paddingHorizontal: spacing.pageX,
    paddingTop: spacing.md,
    paddingBottom: spacing.sm,
    gap: spacing.sm,
  },
  searchInput: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2,
    ...typography.bodyMd,
  },
  filterRow: { flexDirection: 'row', gap: spacing.sm },
  filterPill: {
    paddingHorizontal: spacing.md,
    paddingVertical: 6,
    borderRadius: radius.full,
    borderWidth: 1,
  },
  filterText: { ...typography.labelMd },
  listContent: { paddingBottom: spacing.xxxl },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.md,
    borderBottomWidth: 1,
    gap: spacing.sm,
  },
  avatar: {
    width: 38,
    height: 38,
    borderRadius: radius.full,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: { ...typography.titleMd },
  rowBody: { flex: 1, gap: 2 },
  rowName: { ...typography.titleMd },
  rowPhone: { ...typography.monoSm },
  trustChip: {
    borderWidth: 1,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
    paddingVertical: 4,
  },
  trustText: { ...typography.labelSm },
  iconBtn: { padding: 6 },
  emptyWrap: { padding: spacing.pageX },
  importCard: {
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.lg,
    gap: spacing.md,
  },
  emptyTitle: { ...typography.titleMd },
  emptyBody: { ...typography.bodyMd },
  primaryBtn: {
    paddingVertical: spacing.md,
    borderRadius: radius.sm,
    alignItems: 'center',
  },
  primaryBtnText: { ...typography.labelLg },
});
