/**
 * app/(tabs)/keypad.tsx — Familiar Google Phone–style numeric dial pad.
 *
 * Offers both:
 *  - Call (tel:): opens the native OS cellular dialer
 *  - Protected call: opens Hahlou's active session monitor (activates ONLY when started)
 */

import { fetchDeviceContacts } from '@/services/contacts';
import * as Haptics from 'expo-haptics';
import { useRouter } from 'expo-router';
import { SymbolView } from 'expo-symbols';
import React, { useEffect, useMemo, useState } from 'react';
import {
  Linking,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { EditorialHeader } from '@/components/EditorialChrome';
import { radius, spacing, typography } from '@/constants/Colors';
import { normalizePhone, useApp } from '@/context/AppContext';

const KEYS: Array<Array<{ d: string; sub?: string }>> = [
  [{ d: '1' }, { d: '2', sub: 'ABC' }, { d: '3', sub: 'DEF' }],
  [{ d: '4', sub: 'GHI' }, { d: '5', sub: 'JKL' }, { d: '6', sub: 'MNO' }],
  [{ d: '7', sub: 'PQRS' }, { d: '8', sub: 'TUV' }, { d: '9', sub: 'WXYZ' }],
  [{ d: '*' }, { d: '0', sub: '+' }, { d: '#' }],
];

export default function KeypadScreen() {
  const router = useRouter();
  const { colors, isTrustedPhone } = useApp();

  const [number, setNumber] = useState('');
  const [contactsIndex, setContactsIndex] = useState<Array<{ name: string; phone: string }>>([]);

  useEffect(() => {
    if (Platform.OS === 'web') return;
    fetchDeviceContacts(false)
      .then((res) => {
        if (!res.granted) return;
        setContactsIndex(res.contacts.map((c) => ({ name: c.name, phone: c.phone })));
      })
      .catch(() => {
        // Contacts optional on keypad
      });
  }, []);

  const matched = useMemo(() => {
    const clean = normalizePhone(number);
    if (clean.length < 3) return null;
    return (
      contactsIndex.find((c) => normalizePhone(c.phone).includes(clean)) ?? null
    );
  }, [number, contactsIndex]);

  const tapDigit = (d: string) => {
    if (Platform.OS !== 'web') {
      Haptics.selectionAsync().catch(() => {});
    }
    setNumber((prev) => (prev.length < 20 ? prev + d : prev));
  };

  const handleNativeCall = () => {
    const clean = number.trim();
    if (!clean) return;
    Linking.openURL(`tel:${clean}`).catch(() => {});
  };

  const handleProtectedCall = () => {
    router.push({
      pathname: '/(tabs)/monitor',
      params: {
        number: number.trim(),
        name: matched?.name ?? '',
      },
    });
  };

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <EditorialHeader title="Keypad" rightText="DIAL & CHECK" />

      <View style={styles.container}>
        {/* Number Display */}
        <View style={styles.displayArea}>
          <Text
            style={[styles.numberText, { color: colors.onSurface }]}
            numberOfLines={1}
            adjustsFontSizeToFit
          >
            {number || 'Enter number'}
          </Text>
          <View style={styles.matchSlot}>
            {matched ? (
              <Text
                style={[
                  styles.matchText,
                  {
                    color: isTrustedPhone(matched.phone)
                      ? colors.primary
                      : colors.onSurfaceVariant,
                  },
                ]}
              >
                {matched.name}
                {isTrustedPhone(matched.phone) ? ' · Trusted' : ''}
              </Text>
            ) : number ? (
              <Text style={[styles.matchText, { color: colors.onSurfaceVariant }]}>
                Not in contacts
              </Text>
            ) : (
              <Text style={[styles.matchText, { color: colors.outline }]}>
                Use Protected call for live Hahlou monitoring
              </Text>
            )}
          </View>
        </View>

        {/* Dial Pad Grid */}
        <View style={styles.pad}>
          {KEYS.map((row, ri) => (
            <View key={ri} style={styles.padRow}>
              {row.map((k) => (
                <Pressable
                  key={k.d}
                  accessibilityRole="button"
                  accessibilityLabel={k.d}
                  onPress={() => tapDigit(k.d)}
                  onLongPress={() => {
                    if (k.d === '0') tapDigit('+');
                  }}
                  style={({ pressed }) => [
                    styles.keyBtn,
                    {
                      backgroundColor: pressed
                        ? colors.surfaceHigh
                        : colors.surfaceLow,
                      borderColor: colors.outlineVariant,
                    },
                  ]}
                >
                  <Text style={[styles.keyDigit, { color: colors.onSurface }]}>
                    {k.d}
                  </Text>
                  {k.sub ? (
                    <Text
                      style={[styles.keySub, { color: colors.onSurfaceVariant }]}
                    >
                      {k.sub}
                    </Text>
                  ) : null}
                </Pressable>
              ))}
            </View>
          ))}
        </View>

        {/* Call Actions */}
        <View style={styles.actionRow}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Start protected call check"
            onPress={handleProtectedCall}
            style={[
              styles.protectedBtn,
              {
                borderColor: colors.primary,
                backgroundColor: colors.surfaceLow,
              },
            ]}
          >
            <SymbolView
              name={{ ios: 'shield.fill', android: 'security', web: 'security' }}
              tintColor={colors.primary}
              size={18}
            />
            <Text style={[styles.protectedText, { color: colors.primary }]}>
              Protected
            </Text>
          </Pressable>

          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Place cellular call"
            onPress={handleNativeCall}
            disabled={!number}
            style={[
              styles.callBtn,
              {
                backgroundColor: number ? colors.primary : colors.surfaceContainer,
              },
            ]}
          >
            <SymbolView
              name={{ ios: 'phone.fill', android: 'call', web: 'call' }}
              tintColor={number ? colors.onPrimary : colors.outline}
              size={22}
            />
          </Pressable>

          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Delete digit"
            onPress={() => setNumber((prev) => prev.slice(0, -1))}
            onLongPress={() => setNumber('')}
            style={styles.backspaceBtn}
          >
            <SymbolView
              name={{ ios: 'delete.left', android: 'backspace', web: 'backspace' }}
              tintColor={colors.onSurfaceVariant}
              size={22}
            />
          </Pressable>
        </View>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  container: {
    flex: 1,
    justifyContent: 'space-between',
    paddingHorizontal: spacing.pageX,
    paddingVertical: spacing.xl,
  },
  displayArea: {
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 84,
    gap: spacing.xs,
  },
  numberText: {
    fontFamily: 'SpaceMono',
    fontSize: 32,
    fontWeight: '500',
    letterSpacing: 1,
    fontVariant: ['tabular-nums'],
  },
  matchSlot: {
    minHeight: 20,
  },
  matchText: {
    ...typography.labelMd,
  },
  pad: {
    gap: spacing.md,
  },
  padRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  keyBtn: {
    flex: 1,
    height: 68,
    borderRadius: radius.full,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  keyDigit: {
    fontFamily: 'SpaceMono',
    fontSize: 24,
    fontWeight: '500',
    fontVariant: ['tabular-nums'],
  },
  keySub: {
    ...typography.labelSm,
    fontSize: 10,
    letterSpacing: 1,
  },
  actionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: spacing.md,
  },
  protectedBtn: {
    flex: 1,
    height: 52,
    borderRadius: radius.full,
    borderWidth: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: spacing.xs,
  },
  protectedText: {
    ...typography.labelLg,
  },
  callBtn: {
    width: 68,
    height: 68,
    borderRadius: radius.full,
    alignItems: 'center',
    justifyContent: 'center',
  },
  backspaceBtn: {
    flex: 1,
    height: 52,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
