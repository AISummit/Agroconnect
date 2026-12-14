/**
 * Brand tokens shared with the web app (frontend/src/app/globals.css).
 * Forest green = primary, fresh green = accent, warm off-white = surface.
 * Sizes are chosen for low-literacy, one-handed use on cheap Android phones:
 * the smallest pressable is 48x48 and body text never drops below 16.
 */
export const colors = {
  forest50: "#ecfdf3",
  forest100: "#d3f8e2",
  forest200: "#a8efc7",
  forest300: "#6fdfa4",
  forest400: "#3ec67c",
  forest500: "#22c55e",
  forest600: "#14532d",
  forest700: "#114526",
  forest800: "#0d361f",
  forest900: "#082616",

  fresh400: "#4ade80",
  fresh500: "#22c55e",
  fresh600: "#16a34a",

  sand50: "#fdfcf9",
  sand100: "#faf8f3",
  sand200: "#f1ede1",
  sand300: "#e2ded4",
  sand400: "#cfc8b8",

  clay500: "#b45309",
  clay600: "#92400e",

  surface: "#faf8f3",
  surfaceElevated: "#ffffff",
  surfaceSunken: "#f1ede1",
  ink: "#14211a",
  muted: "#4b5a51",
  line: "#e2ded4",
  primary: "#14532d",
  primaryHover: "#0d361f",
  onPrimary: "#ffffff",
  accent: "#16a34a",
  accentSoft: "#ecfdf3",
  danger: "#b91c1c",
  dangerSoft: "#fef2f2",
  warning: "#92400e",
  warningSoft: "#fffbeb",
  info: "#1d4ed8",
  infoSoft: "#eff6ff",
  focus: "#15803d",
  white: "#ffffff",
  black: "#000000",
} as const;

export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
} as const;

export const radius = {
  sm: 8,
  md: 12,
  lg: 16,
  pill: 999,
} as const;

export const fontSize = {
  caption: 13,
  body: 16,
  bodyLarge: 18,
  title: 22,
  heading: 26,
  display: 32,
} as const;

/** Minimum touch target recommended by WCAG 2.2 / Android Material (48dp). */
export const TOUCH_TARGET = 48;

export const shadow = {
  card: {
    shadowColor: colors.forest900,
    shadowOpacity: 0.08,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 4 },
    elevation: 2,
  },
} as const;

export const theme = { colors, spacing, radius, fontSize, shadow, TOUCH_TARGET };
export type Theme = typeof theme;
