/**
 * Hahlou Design System — Minimalist Editorial Dark tokens from Stitch DESIGN.md.
 *
 * Single source of truth for palette, typography, spacing, and shape.
 * Flat, hairline-divided surfaces: zero gradients, glows, or drop shadows.
 */

export const palette = {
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
    onSurface: '#DFE4E0',
    onSurfaceVariant: '#BFC9C2',
    outline: '#89938D',
    outlineVariant: '#3F4944',     // 1px hairline dividers
  },
  light: {
    primary: '#236A51',
    onPrimary: '#FFFFFF',
    primaryContainer: '#7FC4A6',
    secondary: '#775A00',
    onSecondary: '#FFFFFF',
    tertiary: '#A23D31',
    onTertiary: '#FFFFFF',
    error: '#BA1A1A',
    onError: '#FFFFFF',
    background: '#F6FAF6',
    surface: '#F6FAF6',
    surfaceLowest: '#FFFFFF',
    surfaceLow: '#F0F5F1',
    surfaceContainer: '#EAEFEB',
    surfaceHigh: '#E5E9E5',
    onSurface: '#181D1B',
    onSurfaceVariant: '#3F4944',
    outline: '#6F7973',
    outlineVariant: '#BFC9C2',
  },
} as const;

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

// ── Spacing (4px base grid matching Stitch DESIGN.md) ─────────────────────
export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
  xxxl: 48,
  pageX: 24,
} as const;

// ── Crisp editorial radii (0px–4px) ───────────────────────────────────────
export const radius = {
  none: 0,
  sm: 4,
  md: 4,
  lg: 4,
  xl: 4,
  full: 9999,
} as const;

// ── Typography scale ──────────────────────────────────────────────────────
export const typography = {
  display: { fontSize: 32, fontWeight: '500' as const, lineHeight: 36, letterSpacing: -0.75 },
  headlineLg: { fontSize: 24, fontWeight: '500' as const, lineHeight: 30, letterSpacing: -0.3 },
  headlineSm: { fontSize: 20, fontWeight: '500' as const, lineHeight: 26, letterSpacing: -0.2 },
  titleMd: { fontSize: 16, fontWeight: '600' as const, lineHeight: 22 },
  bodyLg: { fontSize: 15, fontWeight: '400' as const, lineHeight: 23 },
  bodyMd: { fontSize: 14, fontWeight: '400' as const, lineHeight: 20 },
  labelLg: { fontSize: 14, fontWeight: '500' as const, lineHeight: 18, letterSpacing: 0.1 },
  labelMd: { fontSize: 12, fontWeight: '500' as const, lineHeight: 16, letterSpacing: 0.3 },
  labelSm: { fontSize: 12, fontWeight: '500' as const, lineHeight: 14, letterSpacing: 0.4 },
  monoLg: {
    fontFamily: 'SpaceMono',
    fontSize: 32,
    fontWeight: '500' as const,
    lineHeight: 36,
    letterSpacing: -0.75,
  },
  monoMd: { fontFamily: 'SpaceMono', fontSize: 14, fontWeight: '500' as const, lineHeight: 18 },
  monoSm: { fontFamily: 'SpaceMono', fontSize: 12, fontWeight: '400' as const, lineHeight: 16 },
};

// Expo default template compatibility
const defaultTheme = {
  light: {
    text: palette.light.onSurface,
    background: palette.light.background,
    tint: palette.light.primary,
    tabIconDefault: palette.light.onSurfaceVariant,
    tabIconSelected: palette.light.primary,
  },
  dark: {
    text: colors.onSurface,
    background: colors.background,
    tint: colors.primary,
    tabIconDefault: colors.onSurfaceVariant,
    tabIconSelected: colors.primary,
  },
};

export default defaultTheme;
