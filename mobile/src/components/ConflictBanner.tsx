/**
 * Conflict UI: shown when the server copy moved on while the farmer was offline.
 * The local draft is never discarded automatically — the farmer chooses.
 */
import React, { useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { formatRelative } from "../lib/format";
import { useSettings } from "../settings/SettingsProvider";
import type { DraftListing } from "../store/draftStore";
import { resolveConflictKeepLocal, resolveConflictUseServer } from "../sync/actions";
import { colors, fontSize, spacing } from "../theme/tokens";
import { Button, Notice } from "./ui";

export function ConflictBanner({ draft, onResolved }: { draft: DraftListing; onResolved: () => void }) {
  const { t } = useSettings();
  const [busy, setBusy] = useState<"keep" | "server" | null>(null);
  if (!draft.conflict) return null;

  const when = draft.conflict.serverUpdatedAt ? formatRelative(draft.conflict.serverUpdatedAt) : "—";

  return (
    <Notice
      tone="danger"
      title={t("conflictTitle")}
      action={
        <View style={styles.actions}>
          <Button
            title={t("keepMine")}
            compact
            loading={busy === "keep"}
            onPress={async () => {
              setBusy("keep");
              try {
                await resolveConflictKeepLocal(draft.id);
                onResolved();
              } finally {
                setBusy(null);
              }
            }}
          />
          <Button
            title={t("useServer")}
            variant="secondary"
            compact
            loading={busy === "server"}
            onPress={async () => {
              setBusy("server");
              try {
                await resolveConflictUseServer(draft.id);
                onResolved();
              } finally {
                setBusy(null);
              }
            }}
          />
        </View>
      }
    >
      <Text style={styles.body}>{t("conflictBody")}</Text>
      <Text style={styles.meta}>{draft.conflict.serverMessage}</Text>
      <Text style={styles.meta}>
        {t("serverUpdatedAt", { when })} · {t("localUpdatedAt", { when: formatRelative(draft.updatedAt) })}
      </Text>
    </Notice>
  );
}

const styles = StyleSheet.create({
  actions: { gap: spacing.sm },
  body: { color: colors.ink, fontSize: fontSize.body },
  meta: { color: colors.muted, fontSize: fontSize.caption, marginTop: spacing.xs },
});
