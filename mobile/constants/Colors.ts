/**
 * Hahlou Design System — Pixel Blue · Borderless Tonal (Google Phone / Material 3).
 *
 * Single source of truth for palette, typography, spacing, and shape.
 * Soft tonal surface steps with zero heavy borders, gradients, or drop shadows.
 */

export interface AppPalette {
  primary: string;
  onPrimary: string;
  primaryContainer: string;
  secondary: string;
  onSecondary: string;
  tertiary: string;
  onTertiary: string;
  error: string;
  onError: string;
  background: string;
  surface: string;
  surfaceLowest: string;
  surfaceLow: string;
  surfaceContainer: string;
  surfaceHigh: string;
  onSurface: string;
  onSurfaceVariant: string;
  outline: string;
  outlineVariant: string;
  // Google Phone semantic & navigation tokens
  callGreen: string;
  onCallGreen: string;
  safeContainer: string;
  warnContainer: string;
  dangerContainer: string;
  navIndicator: string;
  navBackground: string;
}

export const palette: { dark: AppPalette; light: AppPalette } = {
  dark: {
    primary: '#A8C7FA',
    onPrimary: '#062E6F',
    primaryContainer: '#004A77',
    secondary: '#FDE293',
    onSecondary: '#3F2E00',
    tertiary: '#F2B8B5',
    onTertiary: '#601410',
    error: '#F2B8B5',
    onError: '#601410',
    background: '#131314',
    surface: '#131314',
    surfaceLowest: '#1B1B1C',
    surfaceLow: '#1E1F20',
    surfaceContainer: '#282A2C',
    surfaceHigh: '#333538',
    onSurface: '#E3E3E3',
    onSurfaceVariant: '#A8ABB0',
    outline: '#8E918F',
    outlineVariant: 'rgba(255, 255, 255, 0.08)',
    callGreen: '#6DD58C',
    onCallGreen: '#0A3818',
    safeContainer: '#142B1E',
    warnContainer: '#3A2E14',
    dangerContainer: '#411818',
    navIndicator: '#004A77',
    navBackground: '#1E1F20',
  },
  light: {
    primary: '#1A73E8',
    onPrimary: '#FFFFFF',
    primaryContainer: '#D3E3FD',
    secondary: '#8A5A00',
    onSecondary: '#FFFFFF',
    tertiary: '#B3261E',
    onTertiary: '#FFFFFF',
    error: '#B3261E',
    onError: '#FFFFFF',
    background: '#F8F9FA',
    surface: '#F8F9FA',
    surfaceLowest: '#FFFFFF',
    surfaceLow: '#FFFFFF',
    surfaceContainer: '#EEF2F6',
    surfaceHigh: '#E3E8EE',
    onSurface: '#1F1F1F',
    onSurfaceVariant: '#5F6368',
    outline: '#747775',
    outlineVariant: 'rgba(17, 24, 39, 0.08)',
    callGreen: '#146C2E',
    onCallGreen: '#FFFFFF',
    safeContainer: '#E6F4EA',
    warnContainer: '#FEF7E0',
    dangerContainer: '#FCE8E6',
    navIndicator: '#D3E3FD',
    navBackground: '#F0F4F9',
  },
};

// Default static fallback for legacy components that don't yet consume useTheme()
export const colors = palette.dark;

// ── Backward-compatible semantic tokens used by shared components ─────────
export const brand = {
  primary: colors.primary,
  primaryLight: colors.primaryContainer,
  primaryDark: colors.onPrimary,
  gradient: [colors.primary, colors.primaryContainer] as const,
};

export const surface = {
  background: colors.background,
  card: colors.surfaceLow,
  cardBorder: colors.outlineVariant,
  elevated: colors.surfaceContainer,
  input: colors.surfaceLowest,
};

export const text = {
  primary: colors.onSurface,
  secondary: colors.onSurfaceVariant,
  muted: colors.outline,
  inverse: colors.onPrimary,
};

export const risk = {
  high: {
    bg: colors.surfaceLow,
    text: colors.tertiary,
    border: colors.error,
    icon: colors.error,
  },
  suspicious: {
    bg: colors.surfaceLow,
    text: colors.secondary,
    border: colors.secondary,
    icon: colors.secondary,
  },
  uncertain: {
    bg: colors.surfaceLow,
    text: colors.secondary,
    border: colors.outlineVariant,
    icon: colors.secondary,
  },
  low: {
    bg: colors.surfaceLow,
    text: colors.primary,
    border: colors.outlineVariant,
    icon: colors.primary,
  },
};

export const verdict = {
  ai: {
    bgStart: colors.surfaceLow,
    bgEnd: colors.surfaceLow,
    border: colors.error,
    text: colors.tertiary,
    icon: '!',
  },
  human: {
    bgStart: colors.surfaceLow,
    bgEnd: colors.surfaceLow,
    border: colors.primary,
    text: colors.primary,
    icon: '✓',
  },
  uncertain: {
    bgStart: colors.surfaceLow,
    bgEnd: colors.surfaceLow,
    border: colors.secondary,
    text: colors.secondary,
    icon: '?',
  },
};

export const status = {
  success: colors.primary,
  warning: colors.secondary,
  error: colors.error,
  info: colors.onSurfaceVariant,
};

// ── Spacing (4px base grid) ───────────────────────────────────────────────
export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
  xxxl: 48,
  pageX: 20,
} as const;

// ── Material 3 / Google Phone tonal radii ─────────────────────────────────
export const radius = {
  none: 0,
  sm: 10,
  md: 16,
  lg: 20,
  xl: 28,
  full: 9999,
} as const;

// ── Typography scale ──────────────────────────────────────────────────────
export const typography = {
  display: { fontSize: 30, fontWeight: '600' as const, lineHeight: 36, letterSpacing: -0.6 },
  headlineLg: { fontSize: 24, fontWeight: '600' as const, lineHeight: 30, letterSpacing: -0.3 },
  headlineSm: { fontSize: 19, fontWeight: '600' as const, lineHeight: 25, letterSpacing: -0.2 },
  titleMd: { fontSize: 16, fontWeight: '600' as const, lineHeight: 22 },
  bodyLg: { fontSize: 15, fontWeight: '400' as const, lineHeight: 22 },
  bodyMd: { fontSize: 14, fontWeight: '400' as const, lineHeight: 20 },
  labelLg: { fontSize: 14, fontWeight: '600' as const, lineHeight: 18, letterSpacing: 0.1 },
  labelMd: { fontSize: 12, fontWeight: '500' as const, lineHeight: 16, letterSpacing: 0.2 },
  labelSm: { fontSize: 11, fontWeight: '500' as const, lineHeight: 14, letterSpacing: 0.3 },
  monoLg: {
    fontFamily: 'SpaceMono',
    fontSize: 30,
    fontWeight: '500' as const,
    lineHeight: 36,
    letterSpacing: -0.6,
    fontVariant: ['tabular-nums'] as ('tabular-nums')[],
  },
  monoMd: {
    fontFamily: 'SpaceMono',
    fontSize: 14,
    fontWeight: '500' as const,
    lineHeight: 18,
    fontVariant: ['tabular-nums'] as ('tabular-nums')[],
  },
  monoSm: {
    fontFamily: 'SpaceMono',
    fontSize: 12,
    fontWeight: '400' as const,
    lineHeight: 16,
    fontVariant: ['tabular-nums'] as ('tabular-nums')[],
  },
};

const defaultTheme = {
  light: {
    text: palette.light.onSurface,
    background: palette.light.background,
    tint: palette.light.primary,
    tabIconDefault: palette.light.onSurfaceVariant,
    tabIconSelected: palette.light.primary,
  },
  dark: {
    text: palette.dark.onSurface,
    background: palette.dark.background,
    tint: palette.dark.primary,
    tabIconDefault: palette.dark.onSurfaceVariant,
    tabIconSelected: palette.dark.primary,
  },
};

export default defaultTheme;
