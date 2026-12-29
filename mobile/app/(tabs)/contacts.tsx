/**
 * app/(tabs)/contacts.tsx — Contacts (Pixel Blue · Borderless Tonal).
 *
 * Google Phone pill search bar, compact tonal filter pills, colorful initial
 * avatars, quiet Trusted pill toggle, and clean native call action.
 * Preserves expo-contacts permission import and local trust toggling.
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

import { radius, spacing } from '@/constants/Colors';
import { normalizePhoneE164, useApp } from '@/context/AppContext';
import { fetchDeviceContacts, type DeviceContact } from '@/services/contacts';
import {
  getTelecomCapabilities,
  syncCallDirectoryNumbers,
} from '@/services/telecomBridge';

type FilterTab = 'all' | 'trusted';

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

export default function ContactsScreen() {
  const router = useRouter();
  const {
    colors,
    resolvedTheme,
    isTrustedPhone,
    toggleTrustedPhone,
    isAuthenticatedV2,
    syncTrustedContactsToBackend,
    trustedPhones,
    user,
  } = useApp();
  const isDark = resolvedTheme === 'dark';

  const handleToggleTrust = useCallback(
    (phone: string) => {
      toggleTrustedPhone(phone);
      if (isAuthenticatedV2) {
        setTimeout(() => {
          syncTrustedContactsToBackend().catch(() => {});
        }, 50);
      }
      if (getTelecomCapabilities().nativeModuleAvailable) {
        const phoneE164 = normalizePhoneE164(phone);
        if (phoneE164) {
          const allEntries = trustedPhones
            .map((p) => normalizePhoneE164(p))
            .filter((p): p is string => Boolean(p))
            .map((num) => ({
              phoneE164: num,
              label: 'Hahlou Trusted',
              action: 'allow' as const,
            }));
          syncCallDirectoryNumbers(allEntries).catch(() => {});
        }
      }
    },
    [isAuthenticatedV2, syncTrustedContactsToBackend, toggleTrustedPhone, trustedPhones],
  );

  const [contacts, setContacts] = useState<DeviceContact[]>([]);
  const [granted, setGranted] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterTab>('all');

  const load = useCallback(async (askPermission: boolean, forceRefresh: boolean = false) => {
    setLoading(true);
    try {
      const res = await fetchDeviceContacts(askPermission, forceRefresh);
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

  const userInitials = user?.name ? getInitials(user.name) : 'U';

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <View style={styles.headerStack}>
        {/* Google Phone Pill Search Bar */}
        <View
          style={[
            styles.searchBar,
            { backgroundColor: colors.surfaceContainer },
          ]}
        >
          <View style={styles.searchIconSlot}>
            <SymbolView
              name={{ ios: 'magnifyingglass', android: 'search', web: 'search' }}
              tintColor={colors.onSurfaceVariant}
              size={18}
            />
          </View>
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="Search contacts"
            placeholderTextColor={colors.onSurfaceVariant}
            accessibilityLabel="Search contacts"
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

        {/* Quiet Filter Pills */}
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
          {granted && contacts.length > 0 ? (
            <Pressable
              accessibilityRole="button"
              onPress={() => load(true, true)}
              style={{ marginLeft: 'auto', paddingRight: 4 }}
            >
              <Text style={[styles.countLabel, { color: colors.onSurfaceVariant }]}>
                {filtered.length} {filtered.length === 1 ? 'contact' : 'contacts'} · Refresh
              </Text>
            </Pressable>
          ) : null}
        </View>
      </View>

      {granted === false ? (
        <View style={styles.emptyWrap}>
          <View
            style={[
              styles.importCard,
              { backgroundColor: colors.surfaceLow },
            ]}
          >
            <View
              style={[
                styles.importIconWrap,
                { backgroundColor: colors.primaryContainer },
              ]}
            >
              <SymbolView
                name={{ ios: 'person.crop.circle.badge.plus', android: 'person_add', web: 'person_add' }}
                tintColor={colors.primary}
                size={26}
              />
            </View>
            <Text style={[styles.emptyTitle, { color: colors.onSurface }]}>
              Import phone contacts
            </Text>
            <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
              {Platform.OS === 'web'
                ? 'Contacts import is available on Android and iOS devices.'
                : 'Allow native Contacts access to browse callers and mark trusted numbers locally.'}
            </Text>
            {Platform.OS !== 'web' ? (
              <Pressable
                accessibilityRole="button"
                onPress={() => load(true)}
                style={[styles.primaryBtn, { backgroundColor: colors.primary }]}
              >
                <Text
                  style={[
                    styles.primaryBtnText,
                    { color: isDark ? '#041E49' : '#FFFFFF' },
                  ]}
                >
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
          ItemSeparatorComponent={() => <View style={styles.separator} />}
          renderItem={({ item }) => {
            const trusted = isTrustedPhone(item.phone);
            const tint = getAvatarTint(item.name, isDark);
            return (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={`Protected check for ${item.name}`}
                onPress={() =>
                  router.push({
                    pathname: '/(tabs)/monitor',
                    params: { name: item.name, number: item.phone },
                  })
                }
                style={({ pressed }) => [
                  styles.row,
                  {
                    backgroundColor: pressed
                      ? colors.surfaceContainer
                      : colors.surfaceLow,
                  },
                ]}
              >
                <View style={[styles.avatar, { backgroundColor: tint.bg }]}>
                  <Text style={[styles.avatarText, { color: tint.fg }]}>
                    {getInitials(item.name)}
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
                  accessibilityLabel={
                    trusted ? `Remove trust from ${item.name}` : `Mark ${item.name} as trusted`
                  }
                  onPress={() => handleToggleTrust(item.phone)}
                  style={[
                    styles.trustPill,
                    {
                      backgroundColor: trusted
                        ? colors.primaryContainer
                        : colors.surfaceContainer,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.trustText,
                      {
                        color: trusted
                          ? colors.primary
                          : colors.onSurfaceVariant,
                      },
                    ]}
                  >
                    {trusted ? 'Trusted' : 'Trust'}
                  </Text>
                </Pressable>

                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={`Call ${item.name}`}
                  hitSlop={8}
                  onPress={() => Linking.openURL(`tel:${item.phone}`).catch(() => {})}
                  style={({ pressed }) => [
                    styles.callBtn,
                    {
                      backgroundColor: pressed
                        ? colors.primaryContainer
                        : 'transparent',
                    },
                  ]}
                >
                  <SymbolView
                    name={{ ios: 'phone.fill', android: 'call', web: 'call' }}
                    tintColor={colors.onSurfaceVariant}
                    size={19}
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
                {loading ? 'Loading contacts…' : 'No matching contacts'}
              </Text>
              <Text style={[styles.emptyBody, { color: colors.onSurfaceVariant }]}>
                {loading
                  ? 'Fetching your device directory.'
                  : filter === 'trusted'
                    ? 'Tap Trust on any contact to keep them here.'
                    : 'Try a different name or phone number.'}
              </Text>
            </View>
          }
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  headerStack: {
    paddingHorizontal: 16,
    paddingTop: 10,
    paddingBottom: 12,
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
  searchIconSlot: {
    width: 24,
    alignItems: 'center',
    justifyContent: 'center',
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
  countLabel: {
    fontSize: 12,
    fontWeight: '500',
    marginLeft: 'auto',
    paddingRight: 4,
  },
  listContent: {
    paddingBottom: spacing.xxxl,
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
  avatar: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: {
    fontSize: 15,
    fontWeight: '700',
    letterSpacing: 0.3,
  },
  rowBody: {
    flex: 1,
    gap: 2,
  },
  rowName: {
    fontSize: 16,
    fontWeight: '500',
  },
  rowPhone: {
    fontSize: 13,
    fontVariant: ['tabular-nums'],
  },
  trustPill: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.full,
  },
  trustText: {
    fontSize: 12,
    fontWeight: '600',
  },
  callBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  emptyWrap: {
    paddingHorizontal: 16,
    paddingTop: 12,
  },
  importCard: {
    borderRadius: 24,
    padding: 24,
    gap: 12,
    alignItems: 'center',
  },
  importIconWrap: {
    width: 56,
    height: 56,
    borderRadius: 28,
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
    fontSize: 17,
    fontWeight: '600',
    textAlign: 'center',
  },
  emptyBody: {
    fontSize: 14,
    textAlign: 'center',
    lineHeight: 20,
  },
  primaryBtn: {
    marginTop: 6,
    paddingHorizontal: 24,
    paddingVertical: 14,
    borderRadius: radius.full,
    alignItems: 'center',
    width: '100%',
  },
  primaryBtnText: {
    fontSize: 15,
    fontWeight: '600',
  },
});
