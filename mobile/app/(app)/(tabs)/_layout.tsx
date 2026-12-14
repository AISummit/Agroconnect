import { Tabs } from "expo-router";
import React from "react";
import { Text, type ColorValue } from "react-native";

import { useSettings } from "../../../src/settings/SettingsProvider";
import { colors } from "../../../src/theme/tokens";

/** Emoji icons keep the bundle small and need no icon font (low-data friendly). */
function TabIcon({ glyph, color }: { glyph: string; color: ColorValue }) {
  return <Text style={{ fontSize: 20, color }}>{glyph}</Text>;
}

export default function TabsLayout() {
  const { t } = useSettings();
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.forest700,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: { backgroundColor: colors.surfaceElevated, borderTopColor: colors.line, height: 64, paddingBottom: 8, paddingTop: 6 },
        tabBarLabelStyle: { fontSize: 12, fontWeight: "600" },
      }}
    >
      <Tabs.Screen
        name="index"
        options={{ title: t("home"), tabBarIcon: ({ color }) => <TabIcon glyph="🏠" color={color} /> }}
      />
      <Tabs.Screen
        name="marketplace"
        options={{ title: t("marketplace"), tabBarIcon: ({ color }) => <TabIcon glyph="🧺" color={color} /> }}
      />
      <Tabs.Screen
        name="sell"
        options={{ title: t("sell"), tabBarIcon: ({ color }) => <TabIcon glyph="➕" color={color} /> }}
      />
      <Tabs.Screen
        name="orders"
        options={{ title: t("orders"), tabBarIcon: ({ color }) => <TabIcon glyph="📦" color={color} /> }}
      />
      <Tabs.Screen
        name="more"
        options={{ title: t("settings"), tabBarIcon: ({ color }) => <TabIcon glyph="⚙️" color={color} /> }}
      />
    </Tabs>
  );
}
