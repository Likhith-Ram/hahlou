import { Link, Stack } from 'expo-router';
import { StyleSheet, Text, View } from 'react-native';

import { radius } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';

export default function NotFoundScreen() {
  const { colors } = useApp();

  return (
    <>
      <Stack.Screen options={{ title: 'Not found' }} />
      <View style={[styles.container, { backgroundColor: colors.background }]}>
        <Text style={[styles.title, { color: colors.onSurface }]}>
          This screen doesn&apos;t exist.
        </Text>

        <Link
          href="/(tabs)"
          style={[styles.button, { backgroundColor: colors.primary }]}
        >
          <Text style={[styles.buttonText, { color: colors.onPrimary }]}>
            Back to Recents
          </Text>
        </Link>
      </View>
    </>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 24,
    gap: 16,
  },
  title: {
    fontSize: 18,
    fontWeight: '600',
  },
  button: {
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: radius.full,
  },
  buttonText: {
    fontSize: 14,
    fontWeight: '600',
  },
});
