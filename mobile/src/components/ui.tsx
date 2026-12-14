/**
 * Small, dependency-free component set.
 *
 * Every pressable is at least 48x48 and every label uses the system font at
 * >=16 pt: these are the two rules that matter most on a 5-inch screen held by
 * someone standing in a field.
 */
import React from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
  type StyleProp,
  type TextInputProps,
  type ViewStyle,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, fontSize, radius, shadow, spacing, TOUCH_TARGET } from "../theme/tokens";

export function Screen({
  children,
  scroll = true,
  refreshing,
  onRefresh,
  padded = true,
  style,
}: {
  children: React.ReactNode;
  scroll?: boolean;
  refreshing?: boolean;
  onRefresh?: () => void;
  padded?: boolean;
  style?: StyleProp<ViewStyle>;
}) {
  const inner = <View style={[padded && { padding: spacing.lg }, style]}>{children}</View>;
  return (
    <SafeAreaView style={styles.safe} edges={["top", "left", "right"]}>
      {scroll ? (
        <ScrollView
          contentContainerStyle={{ paddingBottom: spacing.xxl }}
          keyboardShouldPersistTaps="handled"
          refreshControl={
            onRefresh ? (
              <RefreshControl
                refreshing={Boolean(refreshing)}
                onRefresh={onRefresh}
                tintColor={colors.primary}
                colors={[colors.primary]}
              />
            ) : undefined
          }
        >
          <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined}>{inner}</KeyboardAvoidingView>
        </ScrollView>
      ) : (
        <View style={{ flex: 1 }}>{inner}</View>
      )}
    </SafeAreaView>
  );
}

export function Card({
  children,
  style,
  onPress,
  accessibilityLabel,
}: {
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
  onPress?: () => void;
  accessibilityLabel?: string;
}) {
  if (onPress) {
    return (
      <Pressable
        onPress={onPress}
        accessibilityRole="button"
        accessibilityLabel={accessibilityLabel}
        style={({ pressed }) => [styles.card, shadow.card, pressed && { opacity: 0.85 }, style]}
      >
        {children}
      </Pressable>
    );
  }
  return <View style={[styles.card, shadow.card, style]}>{children}</View>;
}

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";

export function Button({
  title,
  onPress,
  variant = "primary",
  loading = false,
  disabled = false,
  compact = false,
  fullWidth = true,
  accessibilityHint,
  style,
}: {
  title: string;
  onPress: () => void;
  variant?: ButtonVariant;
  loading?: boolean;
  disabled?: boolean;
  compact?: boolean;
  fullWidth?: boolean;
  accessibilityHint?: string;
  style?: StyleProp<ViewStyle>;
}) {
  const isDisabled = disabled || loading;
  const palette: Record<ButtonVariant, { bg: string; fg: string; border: string }> = {
    primary: { bg: colors.primary, fg: colors.onPrimary, border: colors.primary },
    secondary: { bg: colors.white, fg: colors.primary, border: colors.primary },
    ghost: { bg: "transparent", fg: colors.primary, border: "transparent" },
    danger: { bg: colors.danger, fg: colors.white, border: colors.danger },
  };
  const tone = palette[variant];

  return (
    <Pressable
      onPress={onPress}
      disabled={isDisabled}
      accessibilityRole="button"
      accessibilityLabel={title}
      accessibilityHint={accessibilityHint}
      accessibilityState={{ disabled: isDisabled, busy: loading }}
      style={({ pressed }) => [
        styles.button,
        {
          backgroundColor: tone.bg,
          borderColor: tone.border,
          minHeight: compact ? TOUCH_TARGET : 52,
          opacity: isDisabled ? 0.55 : pressed ? 0.85 : 1,
        },
        fullWidth && { alignSelf: "stretch" },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator color={tone.fg} />
      ) : (
        <Text style={[styles.buttonLabel, { color: tone.fg }]} numberOfLines={2}>
          {title}
        </Text>
      )}
    </Pressable>
  );
}

export function Badge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "success" | "warning" | "danger" | "neutral" | "info";
}) {
  const map = {
    success: { bg: colors.accentSoft, fg: colors.forest700 },
    warning: { bg: colors.warningSoft, fg: colors.warning },
    danger: { bg: colors.dangerSoft, fg: colors.danger },
    neutral: { bg: colors.surfaceSunken, fg: colors.muted },
    info: { bg: colors.infoSoft, fg: colors.info },
  } as const;
  const c = map[tone];
  return (
    <View style={[styles.badge, { backgroundColor: c.bg }]}>
      <Text style={[styles.badgeLabel, { color: c.fg }]}>{label}</Text>
    </View>
  );
}

export function Field({
  label,
  error,
  hint,
  required,
  helper,
  ...inputProps
}: TextInputProps & {
  label: string;
  error?: string | null;
  hint?: string;
  required?: boolean;
  helper?: string;
}) {
  return (
    <View style={{ marginBottom: spacing.lg }}>
      <Text style={styles.label}>
        {label}
        {required ? <Text style={{ color: colors.danger }}> *</Text> : null}
      </Text>
      <TextInput
        {...inputProps}
        accessibilityLabel={label}
        placeholderTextColor={colors.sand400}
        style={[
          styles.input,
          inputProps.multiline && { minHeight: 96, textAlignVertical: "top", paddingTop: spacing.md },
          error ? { borderColor: colors.danger } : null,
          inputProps.style,
        ]}
      />
      {error ? <Text style={styles.error}>{error}</Text> : null}
      {!error && (hint || helper) ? <Text style={styles.hint}>{hint ?? helper}</Text> : null}
    </View>
  );
}

export function Chip({
  label,
  selected,
  onPress,
  disabled,
}: {
  label: string;
  selected: boolean;
  onPress: () => void;
  disabled?: boolean;
}) {
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityState={{ selected, disabled: Boolean(disabled) }}
      accessibilityLabel={label}
      style={({ pressed }) => [
        styles.chip,
        selected && { backgroundColor: colors.primary, borderColor: colors.primary },
        disabled && { opacity: 0.4 },
        pressed && { opacity: 0.8 },
      ]}
    >
      <Text style={[styles.chipLabel, selected && { color: colors.onPrimary }]}>{label}</Text>
    </Pressable>
  );
}

export function ChipRow({ children }: { children: React.ReactNode }) {
  return <View style={styles.chipRow}>{children}</View>;
}

export function KeyValue({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.keyValue}>
      <Text style={styles.keyValueLabel}>{label}</Text>
      <Text style={styles.keyValueValue}>{value}</Text>
    </View>
  );
}

export function SectionTitle({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <View style={styles.sectionTitleRow}>
      <Text style={styles.sectionTitle}>{children}</Text>
      {action}
    </View>
  );
}

export function StateView({
  loading,
  error,
  empty,
  emptyMessage,
  onRetry,
  loadingMessage = "Loading…",
  retryLabel = "Try again",
  children,
}: {
  loading?: boolean;
  error?: string | null;
  empty?: boolean;
  emptyMessage?: string;
  onRetry?: () => void;
  loadingMessage?: string;
  retryLabel?: string;
  children?: React.ReactNode;
}) {
  if (loading) {
    return (
      <View style={styles.state}>
        <ActivityIndicator color={colors.primary} size="large" />
        <Text style={styles.stateText}>{loadingMessage}</Text>
      </View>
    );
  }
  if (error) {
    return (
      <View style={styles.state}>
        <Text style={[styles.stateText, { color: colors.danger }]}>{error}</Text>
        {onRetry ? <Button title={retryLabel} onPress={onRetry} variant="secondary" compact fullWidth={false} /> : null}
      </View>
    );
  }
  if (empty) {
    return (
      <View style={styles.state}>
        <Text style={styles.stateText}>{emptyMessage ?? "Nothing here yet."}</Text>
      </View>
    );
  }
  return <>{children}</>;
}

export function Notice({
  tone = "info",
  title,
  children,
  action,
}: {
  tone?: "info" | "warning" | "danger" | "success";
  title?: string;
  children?: React.ReactNode;
  action?: React.ReactNode;
}) {
  const map = {
    info: { bg: colors.infoSoft, border: colors.info, fg: colors.info },
    warning: { bg: colors.warningSoft, border: colors.warning, fg: colors.warning },
    danger: { bg: colors.dangerSoft, border: colors.danger, fg: colors.danger },
    success: { bg: colors.accentSoft, border: colors.accent, fg: colors.forest700 },
  } as const;
  const c = map[tone];
  return (
    <View style={[styles.notice, { backgroundColor: c.bg, borderLeftColor: c.border }]}>
      {title ? <Text style={[styles.noticeTitle, { color: c.fg }]}>{title}</Text> : null}
      {typeof children === "string" ? <Text style={styles.noticeBody}>{children}</Text> : children}
      {action ? <View style={{ marginTop: spacing.sm }}>{action}</View> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.surface },
  card: {
    backgroundColor: colors.surfaceElevated,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.line,
    padding: spacing.lg,
    marginBottom: spacing.md,
  },
  button: {
    borderRadius: radius.md,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
  },
  buttonLabel: { fontSize: fontSize.body, fontWeight: "600" },
  badge: { borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 3, alignSelf: "flex-start" },
  badgeLabel: { fontSize: fontSize.caption, fontWeight: "600" },
  label: { fontSize: fontSize.body, fontWeight: "600", color: colors.ink, marginBottom: spacing.xs },
  input: {
    minHeight: 52,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    fontSize: fontSize.body,
    color: colors.ink,
    backgroundColor: colors.white,
  },
  error: { color: colors.danger, fontSize: fontSize.caption, marginTop: spacing.xs },
  hint: { color: colors.muted, fontSize: fontSize.caption, marginTop: spacing.xs },
  chip: {
    minHeight: TOUCH_TARGET,
    paddingHorizontal: spacing.md,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.white,
    alignItems: "center",
    justifyContent: "center",
    marginRight: spacing.sm,
    marginBottom: spacing.sm,
  },
  chipLabel: { fontSize: fontSize.body, color: colors.ink },
  chipRow: { flexDirection: "row", flexWrap: "wrap" },
  keyValue: { flexDirection: "row", justifyContent: "space-between", paddingVertical: spacing.sm, gap: spacing.md },
  keyValueLabel: { color: colors.muted, fontSize: fontSize.body, flexShrink: 1 },
  keyValueValue: { color: colors.ink, fontSize: fontSize.body, fontWeight: "600", flexShrink: 1, textAlign: "right" },
  sectionTitleRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginTop: spacing.lg,
    marginBottom: spacing.sm,
  },
  sectionTitle: { fontSize: fontSize.title, fontWeight: "700", color: colors.forest800 },
  state: { alignItems: "center", paddingVertical: spacing.xl, gap: spacing.md },
  stateText: { fontSize: fontSize.body, color: colors.muted, textAlign: "center" },
  notice: { borderLeftWidth: 4, borderRadius: radius.sm, padding: spacing.md, marginBottom: spacing.md },
  noticeTitle: { fontWeight: "700", fontSize: fontSize.body, marginBottom: spacing.xs },
  noticeBody: { color: colors.ink, fontSize: fontSize.body },
});
