/**
 * components/HahlouLogo.tsx — Custom tilted-landline H mark and animated
 * HAHLOU wordmark with dashed signal bridges.
 *
 * Uses Hahlou's active Pixel Blue palette (light & dark).
 * - <HahlouMark />     : compact icon mark for headers & badges
 * - <HahlouWordmark /> : interactive full wordmark (tap to cycle idle/ringing/connected)
 */

import * as Haptics from 'expo-haptics';
import React, { useEffect, useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import Animated, {
  Easing,
  useAnimatedProps,
  useAnimatedStyle,
  useSharedValue,
  withRepeat,
  withSequence,
  withTiming,
} from 'react-native-reanimated';
import Svg, { G, Path } from 'react-native-svg';

import { radius, spacing, typography } from '@/constants/Colors';
import { useApp } from '@/context/AppContext';

const AnimatedPath = Animated.createAnimatedComponent(Path);

const HANDSET_PATH =
  'M 2 -36 C -8.5 -36, -13.5 -21, -13.5 0 C -13.5 21, -8.5 36, 2 36 L 10.5 36 C 13 36, 14.5 34.4, 14.5 32 L 14.5 21.5 C 14.5 19, 13 17.5, 10.5 17.5 L 5 17.5 C 2.8 17.5, 1.5 16, 1 13.4 C 0.1 9.4, -0.2 5, -0.2 0 C -0.2 -5, 0.1 -9.4, 1 -13.4 C 1.5 -16, 2.8 -17.5, 5 -17.5 L 10.5 -17.5 C 13 -17.5, 14.5 -19, 14.5 -21.5 L 14.5 -32 C 14.5 -34.4, 13 -36, 10.5 -36 Z';

interface HahlouMarkProps {
  size?: number;
  color?: string;
  accentColor?: string;
}

/**
 * Compact standalone tilted-landline H mark with dashed bridge.
 */
export function HahlouMark({
  size = 24,
  color,
  accentColor,
}: HahlouMarkProps) {
  const { colors } = useApp();
  const fg = color ?? colors.onSurface;
  const accent = accentColor ?? colors.primary;

  return (
    <Svg
      width={size}
      height={Math.round(size * 0.72)}
      viewBox="12 22 116 84"
      fill="none"
    >
      <Path
        d="M 46 64 L 94 64"
        stroke={accent}
        strokeWidth={8.5}
        strokeLinecap="round"
        strokeDasharray="10 9"
      />
      <G transform="translate(34, 64) rotate(12)">
        <Path fill={fg} d={HANDSET_PATH} />
      </G>
      <G transform="translate(106, 64) scale(-1, 1) rotate(12)">
        <Path fill={fg} d={HANDSET_PATH} />
      </G>
    </Svg>
  );
}

type LogoState = 'idle' | 'ringing' | 'connected';

interface HahlouWordmarkProps {
  maxWidth?: number;
  interactive?: boolean;
  showStatus?: boolean;
}

/**
 * Full geometric HAHLOU wordmark with two tilted landline handsets forming
 * the leading H, animated dashed signal bridge, and acoustic ring arcs.
 */
export function HahlouWordmark({
  maxWidth = 280,
  interactive = true,
  showStatus = false,
}: HahlouWordmarkProps) {
  const { colors } = useApp();
  const [state, setState] = useState<LogoState>('idle');

  const dashOffset = useSharedValue(0);
  const pulse = useSharedValue(1);
  const arcOpacity = useSharedValue(0);

  useEffect(() => {
    if (state === 'idle') {
      dashOffset.value = withTiming(0, { duration: 240 });
      pulse.value = withTiming(1, { duration: 200 });
      arcOpacity.value = withTiming(0.25, { duration: 240 });
      return;
    }

    if (state === 'ringing') {
      dashOffset.value = withRepeat(
        withTiming(-26, { duration: 680, easing: Easing.linear }),
        -1,
        false,
      );
      arcOpacity.value = withRepeat(
        withSequence(
          withTiming(0.95, { duration: 260 }),
          withTiming(0.15, { duration: 420 }),
        ),
        -1,
        false,
      );
      pulse.value = withRepeat(
        withSequence(
          withTiming(1.03, { duration: 120 }),
          withTiming(0.98, { duration: 120 }),
          withTiming(1.02, { duration: 120 }),
          withTiming(1, { duration: 460 }),
        ),
        -1,
        false,
      );
      return;
    }

    // connected
    dashOffset.value = withRepeat(
      withTiming(-26, { duration: 460, easing: Easing.linear }),
      -1,
      false,
    );
    arcOpacity.value = withTiming(0.6, { duration: 260 });
    pulse.value = withTiming(1, { duration: 200 });
  }, [state, dashOffset, pulse, arcOpacity]);

  const primaryBridgeProps = useAnimatedProps(() => ({
    strokeDashoffset: dashOffset.value,
  }));

  const arcProps = useAnimatedProps(() => ({
    opacity: arcOpacity.value,
  }));

  const scaleStyle = useAnimatedStyle(() => ({
    transform: [{ scale: pulse.value }],
  }));

  const cycleState = () => {
    if (!interactive) return;
    if (Platform.OS !== 'web') {
      Haptics.selectionAsync().catch(() => {});
    }
    setState((prev) =>
      prev === 'idle' ? 'ringing' : prev === 'ringing' ? 'connected' : 'idle',
    );
  };

  const statusLabel =
    state === 'ringing'
      ? 'Screening incoming signal…'
      : state === 'connected'
        ? 'Protected bridge active'
        : 'Tap logo to preview call state';

  const statusColor =
    state === 'connected'
      ? colors.primary
      : state === 'ringing'
        ? colors.secondary
        : colors.onSurfaceVariant;

  const height = Math.round((maxWidth * 128) / 546);

  const logoContent = (
    <Animated.View style={[styles.svgWrap, scaleStyle]}>
      <Svg
        width={maxWidth}
        height={height}
        viewBox="-6 14 544 100"
        fill="none"
      >
        {/* Acoustic ring arcs left */}
        <AnimatedPath
          animatedProps={arcProps}
          d="M 9 49 Q 2 64 9 79"
          stroke={state === 'ringing' ? colors.secondary : colors.primary}
          strokeWidth={2.6}
          strokeLinecap="round"
        />
        <AnimatedPath
          animatedProps={arcProps}
          d="M 2 41 Q -7 64 2 87"
          stroke={state === 'ringing' ? colors.secondary : colors.primary}
          strokeWidth={2}
          strokeLinecap="round"
        />

        {/* Dashed signal bridges forming the H crossbar */}
        <Path
          d="M 59 38 Q 70 31 81 38"
          stroke={colors.outline}
          strokeWidth={2.2}
          strokeLinecap="round"
          strokeDasharray="4 6"
          opacity={state === 'idle' ? 0.55 : 0.9}
        />
        <AnimatedPath
          animatedProps={primaryBridgeProps}
          d="M 42 64 L 98 64"
          stroke={state === 'ringing' ? colors.secondary : colors.primary}
          strokeWidth={5.4}
          strokeLinecap="round"
          strokeDasharray={state === 'connected' ? '9 4' : '7 6'}
        />
        <Path
          d="M 48 90 Q 70 98 92 90"
          stroke={colors.outline}
          strokeWidth={2.2}
          strokeLinecap="round"
          strokeDasharray="4 6"
          opacity={state === 'idle' ? 0.55 : 0.9}
        />

        {/* Left tilted landline handset */}
        <G transform="translate(34, 64) rotate(12)">
          <Path fill={colors.onSurface} d={HANDSET_PATH} />
        </G>

        {/* Right tilted landline handset (mirrored) */}
        <G transform="translate(106, 64) scale(-1, 1) rotate(12)">
          <Path fill={colors.onSurface} d={HANDSET_PATH} />
        </G>

        {/* Acoustic ring arcs right */}
        <AnimatedPath
          animatedProps={arcProps}
          d="M 131 49 Q 138 64 131 79"
          stroke={state === 'ringing' ? colors.secondary : colors.primary}
          strokeWidth={2.6}
          strokeLinecap="round"
        />

        {/* Geometric vector A H L O U */}
        <G fill={colors.onSurface}>
          {/* A */}
          <Path
            fillRule="evenodd"
            d="M 171 27.5 C 171.6 26.5, 172.5 26, 173.8 26 L 182.2 26 C 183.5 26, 184.4 26.5, 185 27.5 L 208.5 99.6 C 208.9 100.9, 208 102, 206.7 102 L 198.2 102 C 197.1 102, 196.2 101.3, 195.8 100.2 L 190 81 L 166 81 L 160.2 100.2 C 159.8 101.3, 158.9 102, 157.8 102 L 149.3 102 C 148 102, 147.1 100.9, 147.5 99.6 Z M 178 40 L 169.3 70.5 L 186.7 70.5 Z"
          />
          {/* H */}
          <Path d="M 222 28 C 222 26.9, 222.9 26, 224 26 L 232 26 C 233.1 26, 234 26.9, 234 28 L 234 58 L 270 58 L 270 28 C 270 26.9, 270.9 26, 272 26 L 280 26 C 281.1 26, 282 26.9, 282 28 L 282 100 C 282 101.1, 281.1 102, 280 102 L 272 102 C 270.9 102, 270 101.1, 270 100 L 270 68.8 L 234 68.8 L 234 100 C 234 101.1, 233.1 102, 232 102 L 224 102 C 222.9 102, 222 101.1, 222 100 Z" />
          {/* L */}
          <Path d="M 304 28 C 304 26.9, 304.9 26, 306 26 L 314 26 C 315.1 26, 316 26.9, 316 28 L 316 91 L 350 91 C 351.1 91, 352 91.9, 352 93 L 352 100 C 352 101.1, 351.1 102, 350 102 L 306 102 C 304.9 102, 304 101.1, 304 100 Z" />
          {/* O */}
          <Path
            fillRule="evenodd"
            d="M 402 24 C 425.2 24, 440.5 40, 440.5 64 C 440.5 88, 425.2 104, 402 104 C 378.8 104, 363.5 88, 363.5 64 C 363.5 40, 378.8 24, 402 24 Z M 402 35 C 385.6 35, 375.5 46.8, 375.5 64 C 375.5 81.2, 385.6 93, 402 93 C 418.4 93, 428.5 81.2, 428.5 64 C 428.5 46.8, 418.4 35, 402 35 Z"
          />
          {/* U */}
          <Path d="M 460 28 C 460 26.9, 460.9 26, 462 26 L 470 26 C 471.1 26, 472 26.9, 472 28 L 472 72.5 C 472 86, 479.8 93, 492 93 C 504.2 93, 512 86, 512 72.5 L 512 28 C 512 26.9, 512.9 26, 514 26 L 522 26 C 523.1 26, 524 26.9, 524 28 L 524 72.5 C 524 92.6, 511.2 104, 492 104 C 472.8 104, 460 92.6, 460 72.5 Z" />
        </G>
      </Svg>
    </Animated.View>
  );

  if (!interactive) {
    return (
      <View style={styles.wrap}>
        {logoContent}
      </View>
    );
  }

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Hahlou logo. ${statusLabel}`}
      onPress={cycleState}
      style={styles.wrap}
    >
      {logoContent}
      {showStatus ? (
        <View style={styles.statusRow}>
          <View style={[styles.statusDot, { backgroundColor: statusColor }]} />
          <Text style={[styles.statusText, { color: statusColor }]}>
            {statusLabel}
          </Text>
        </View>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  wrap: {
    alignItems: 'flex-start',
    gap: spacing.sm,
  },
  svgWrap: {
    alignSelf: 'flex-start',
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing.xs + 2,
  },
  statusDot: {
    width: 6,
    height: 6,
    borderRadius: radius.full,
  },
  statusText: {
    ...typography.monoSm,
  },
});
