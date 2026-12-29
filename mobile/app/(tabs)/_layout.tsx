/**
 * app/(tabs)/_layout.tsx — Familiar Google Phone–style 5-tab bar:
 * Recents, Contacts, Keypad, Check (route: analyze), Settings
 * with Material 3 pill active-tab indicators and borderless tonal surface.
 * (Active call monitor & legacy history stay hidden from the bar.)
 */

import { Tabs } from 'expo-router';
import { SymbolView, type SymbolViewProps } from 'expo-symbols';
import { Platform, StyleSheet, View, type ColorValue } from 'react-native';

import { radius } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';

function TabIcon({
  name,
  color,
  focused,
  indicatorColor,
}: {
  name: SymbolViewProps['name'];
  color: ColorValue;
  focused: boolean;
  indicatorColor: string;
}) {
  return (
    <View
      style={[
        styles.pill,
        { backgroundColor: focused ? indicatorColor : 'transparent' },
      ]}
    >
      <SymbolView name={name} tintColor={color} size={20} />
    </View>
  );
}

export default function TabLayout() {
  const { colors } = useApp();
  const indicatorColor = colors.navIndicator ?? colors.primaryContainer;
  const navBackground = colors.navBackground ?? colors.surfaceContainer;

  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.primary,
        tabBarInactiveTintColor: colors.onSurfaceVariant,
        tabBarStyle: {
          backgroundColor: navBackground,
          borderTopWidth: 0,
          height: Platform.OS === 'android' ? 76 : 88,
          paddingBottom: Platform.OS === 'android' ? 12 : 26,
          paddingTop: 10,
          elevation: 0,
          shadowOpacity: 0,
        },
        tabBarLabelStyle: {
          fontSize: 11,
          fontWeight: '600',
          letterSpacing: 0.2,
          marginTop: 4,
        },
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: 'Recents',
          tabBarIcon: ({ color, focused }) => (
            <TabIcon
              name={{ ios: 'clock.fill', android: 'history', web: 'history' }}
              color={color}
              focused={focused}
              indicatorColor={indicatorColor}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="contacts"
        options={{
          title: 'Contacts',
          tabBarIcon: ({ color, focused }) => (
            <TabIcon
              name={{ ios: 'person.2.fill', android: 'contacts', web: 'contacts' }}
              color={color}
              focused={focused}
              indicatorColor={indicatorColor}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="keypad"
        options={{
          title: 'Keypad',
          tabBarIcon: ({ color, focused }) => (
            <TabIcon
              name={{ ios: 'circle.grid.3x3.fill', android: 'dialpad', web: 'dialpad' }}
              color={color}
              focused={focused}
              indicatorColor={indicatorColor}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="analyze"
        options={{
          title: 'Check',
          tabBarIcon: ({ color, focused }) => (
            <TabIcon
              name={{ ios: 'waveform', android: 'graphic_eq', web: 'graphic_eq' }}
              color={color}
              focused={focused}
              indicatorColor={indicatorColor}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="settings"
        options={{
          title: 'Settings',
          tabBarIcon: ({ color, focused }) => (
            <TabIcon
              name={{ ios: 'gearshape.fill', android: 'settings', web: 'settings' }}
              color={color}
              focused={focused}
              indicatorColor={indicatorColor}
            />
          ),
        }}
      />
      <Tabs.Screen
        name="monitor"
        options={{ href: null, tabBarStyle: { display: 'none' } }}
      />
      <Tabs.Screen name="history" options={{ href: null }} />
    </Tabs>
  );
}

const styles = StyleSheet.create({
  pill: {
    width: 56,
    height: 32,
    borderRadius: radius.full,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
