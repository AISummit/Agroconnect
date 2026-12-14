import { Redirect, Stack } from "expo-router";
import React from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";

import { useAuth } from "../../src/auth/AuthProvider";
import { useSettings } from "../../src/settings/SettingsProvider";
import { colors } from "../../src/theme/tokens";

export default function AppLayout() {
  const { status } = useAuth();
  const { t } = useSettings();

  if (status === "loading") {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.primary} size="large" />
      </View>
    );
  }
  if (status !== "authenticated") return <Redirect href="/login" />;

  return (
    <Stack
      screenOptions={{
        headerStyle: { backgroundColor: colors.surface },
        headerTintColor: colors.forest700,
        headerTitleStyle: { fontWeight: "700" },
        contentStyle: { backgroundColor: colors.surface },
      }}
    >
      <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
      <Stack.Screen name="listing/[id]" options={{ title: t("listingDetail") }} />
      <Stack.Screen name="my-listings" options={{ title: t("myListings") }} />
      <Stack.Screen name="demand" options={{ title: t("demandRequests") }} />
      <Stack.Screen name="notifications" options={{ title: t("notifications") }} />
    </Stack>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: colors.surface },
});
