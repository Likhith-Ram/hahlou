/**
 * Hahlou Design System — High-contrast Light & Dark editorial tokens.
 *
 * Single source of truth for palette, typography, spacing, and shape.
 * Flat, hairline-divided surfaces: zero gradients, glows, or drop shadows.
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
}

export const palette: { dark: AppPalette; light: AppPalette } = {
  dark: {
    primary: '#9AE0C1',            // Celadon-mint — Shield / Monitor / Active
    onPrimary: '#003827',
    primaryContainer: '#7FC4A6',
    secondary: '#E9C263',          // Brass-gold — Challenge / Suspicious
    onSecondary: '#3F2E00',
    tertiary: '#FFC3BA',           // Soft terracotta — Intervene score & waveform
    onTertiary: '#630E08',
    error: '#FFB4AB',              // Intervene destructive & high-severity label
    onError: '#690005',
    background: '#0F1412',         // Deep forest-basalt ground
    surface: '#0F1412',
    surfaceLowest: '#0A0F0D',
    surfaceLow: '#181D1B',
    surfaceContainer: '#1C211E',
    surfaceHigh: '#262B29',
    onSurface: '#E5EBE7',          // Crisp high-contrast primary text
    onSurfaceVariant: '#BFC9C2',
    outline: '#89938D',
    outlineVariant: '#3F4944',     // 1px hairline dividers
  },
  light: {
    primary: '#155D44',            // Deep emerald (>= 7:1 on #F7FAF8)
    onPrimary: '#FFFFFF',
    primaryContainer: '#7FC4A6',
    secondary: '#775300',          // Dark amber (>= 6.5:1 on #F7FAF8)
    onSecondary: '#FFFFFF',
    tertiary: '#9B2C20',           // Deep brick (>= 6.8:1 on #F7FAF8)
    onTertiary: '#FFFFFF',
    error: '#B3261E',
    onError: '#FFFFFF',
    background: '#F7FAF8',         // Bright warm paper ground
    surface: '#F7FAF8',
    surfaceLowest: '#FFFFFF',
    surfaceLow: '#EEF3EF',
    surfaceContainer: '#E7EEE9',
    surfaceHigh: '#DCE4DE',
    onSurface: '#111715',          // Near-black crisp primary text
    onSurfaceVariant: '#3C4742',   // High-contrast secondary text (>= 9:1)
    outline: '#626E68',
    outlineVariant: '#C4CEC8',     // Clean 1px hairline dividers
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

// ── Crisp editorial radii ─────────────────────────────────────────────────
export const radius = {
  none: 0,
  sm: 6,
  md: 8,
  lg: 12,
  xl: 16,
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
  },
  monoMd: { fontFamily: 'SpaceMono', fontSize: 14, fontWeight: '500' as const, lineHeight: 18 },
  monoSm: { fontFamily: 'SpaceMono', fontSize: 12, fontWeight: '400' as const, lineHeight: 16 },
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
