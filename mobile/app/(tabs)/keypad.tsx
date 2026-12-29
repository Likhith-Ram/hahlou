/**
 * app/(tabs)/keypad.tsx — Pure Google Phone numeric dial pad.
 *
 * Borderless tonal circular keys with subtle press scale and haptics,
 * centered number display with matched-contact pill, Google Phone green
 * Call button perfectly centered, and Backspace on the right.
 */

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

import { radius } from '@/constants/Colors';
import { normalizePhone, useApp } from '@/context/AppContext';
import { fetchDeviceContacts } from '@/services/contacts';

const KEYS: Array<Array<{ d: string; sub?: string }>> = [
  [{ d: '1' }, { d: '2', sub: 'ABC' }, { d: '3', sub: 'DEF' }],
  [{ d: '4', sub: 'GHI' }, { d: '5', sub: 'JKL' }, { d: '6', sub: 'MNO' }],
  [{ d: '7', sub: 'PQRS' }, { d: '8', sub: 'TUV' }, { d: '9', sub: 'WXYZ' }],
  [{ d: '*' }, { d: '0', sub: '+' }, { d: '#' }],
];

export default function KeypadScreen() {
  const router = useRouter();
  const { colors, resolvedTheme, isTrustedPhone } = useApp();
  const isDark = resolvedTheme === 'dark';

  const callGreenBg = isDark ? '#6DD58C' : '#146C2E';
  const callGreenFg = isDark ? '#0A3818' : '#FFFFFF';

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

  const handleProtectedCheck = () => {
    const clean = number.trim();
    if (!clean) return;
    router.push({
      pathname: '/(tabs)/monitor',
      params: {
        name: matched?.name || '',
        number: clean,
      },
    });
  };

  const handleDelete = () => {
    if (!number) return;
    if (Platform.OS !== 'web') {
      Haptics.selectionAsync().catch(() => {});
    }
    setNumber((prev) => prev.slice(0, -1));
  };

  return (
    <SafeAreaView
      style={[styles.safeArea, { backgroundColor: colors.background }]}
      edges={['top']}
    >
      <View style={styles.container}>
        {/* Centered Number Display */}
        <View style={styles.displayArea}>
          <Text
            style={[
              styles.numberText,
              {
                color: number ? colors.onSurface : colors.onSurfaceVariant,
                opacity: number ? 1 : 0.4,
              },
            ]}
            numberOfLines={1}
            adjustsFontSizeToFit
          >
            {number || ''}
          </Text>

          <View style={styles.matchSlot}>
            {matched ? (
              <View
                style={[
                  styles.matchPill,
                  {
                    backgroundColor: isTrustedPhone(matched.phone)
                      ? colors.primaryContainer
                      : colors.surfaceContainer,
                  },
                ]}
              >
                <Text
                  style={[
                    styles.matchText,
                    {
                      color: isTrustedPhone(matched.phone)
                        ? colors.primary
                        : colors.onSurface,
                    },
                  ]}
                  numberOfLines={1}
                >
                  {matched.name}
                  {isTrustedPhone(matched.phone) ? ' · Trusted' : ''}
                </Text>
              </View>
            ) : null}
          </View>
        </View>

        {/* Circular Soft Tonal Keypad */}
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
                        ? colors.primaryContainer
                        : colors.surfaceContainer,
                      transform: [{ scale: pressed ? 0.95 : 1 }],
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

        {/* Bottom Call Row: Protected Check | Google Phone green Call | Backspace */}
        <View style={styles.actionRow}>
          {number.trim().length >= 3 ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Run 15-second protected check"
              onPress={handleProtectedCheck}
              style={({ pressed }) => [
                styles.sideSlot,
                styles.backspaceBtn,
                {
                  backgroundColor: colors.primaryContainer,
                  opacity: pressed ? 0.78 : 1,
                },
              ]}
            >
              <SymbolView
                name={{ ios: 'shield.lefthalf.filled', android: 'security', web: 'security' }}
                tintColor={colors.primary}
                size={22}
              />
            </Pressable>
          ) : (
            <View style={styles.sideSlot} />
          )}

          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Place cellular call"
            onPress={handleNativeCall}
            disabled={!number}
            style={({ pressed }) => [
              styles.callBtn,
              {
                backgroundColor: callGreenBg,
                opacity: number ? 1 : 0.45,
                transform: [{ scale: pressed && number ? 0.95 : 1 }],
              },
            ]}
          >
            <SymbolView
              name={{ ios: 'phone.fill', android: 'call', web: 'call' }}
              tintColor={callGreenFg}
              size={28}
            />
          </Pressable>

          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Delete digit"
            disabled={!number}
            onPress={handleDelete}
            onLongPress={() => setNumber('')}
            style={({ pressed }) => [
              styles.sideSlot,
              styles.backspaceBtn,
              !number && styles.backspaceHidden,
              pressed && number ? { opacity: 0.6 } : null,
            ]}
          >
            <SymbolView
              name={{ ios: 'delete.left', android: 'backspace', web: 'backspace' }}
              tintColor={colors.onSurfaceVariant}
              size={24}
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
    justifyContent: 'flex-end',
    paddingHorizontal: 24,
    paddingBottom: 28,
    paddingTop: 24,
    gap: 24,
  },
  displayArea: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'flex-end',
    paddingBottom: 8,
    gap: 10,
  },
  numberText: {
    fontSize: 38,
    fontWeight: '400',
    letterSpacing: 1.2,
    fontVariant: ['tabular-nums'],
    minHeight: 46,
    textAlign: 'center',
  },
  matchSlot: {
    minHeight: 32,
    justifyContent: 'center',
    alignItems: 'center',
  },
  matchPill: {
    paddingHorizontal: 14,
    paddingVertical: 6,
    borderRadius: radius.full,
    maxWidth: 260,
  },
  matchText: {
    fontSize: 13,
    fontWeight: '600',
  },
  pad: {
    gap: 14,
    alignItems: 'center',
  },
  padRow: {
    flexDirection: 'row',
    justifyContent: 'center',
    gap: 22,
  },
  keyBtn: {
    width: 78,
    height: 78,
    borderRadius: 39,
    alignItems: 'center',
    justifyContent: 'center',
  },
  keyDigit: {
    fontSize: 28,
    fontWeight: '400',
    fontVariant: ['tabular-nums'],
    lineHeight: 32,
  },
  keySub: {
    fontSize: 10,
    fontWeight: '600',
    letterSpacing: 1.2,
    marginTop: 1,
  },
  actionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 22,
    paddingTop: 4,
  },
  sideSlot: {
    width: 78,
    height: 78,
    alignItems: 'center',
    justifyContent: 'center',
  },
  callBtn: {
    width: 78,
    height: 78,
    borderRadius: 39,
    alignItems: 'center',
    justifyContent: 'center',
  },
  backspaceBtn: {
    borderRadius: 39,
  },
  backspaceHidden: {
    opacity: 0,
  },
});
