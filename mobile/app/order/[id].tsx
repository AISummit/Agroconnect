/**
 * Order detail: one order with its money breakdown, parties and timeline.
 *
 * Reads `GET /orders/{id}` and `GET /orders/{id}/timeline` (both role-scoped on
 * the server). The screen is deliberately tolerant of optional fields: the API
 * omits what the caller's role may not see, and a farmer should still get a
 * readable page instead of a blank one.
 */
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useCallback, useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { request } from "../../src/api/client";
import type { OrderSummary } from "../../src/api/types";
import { Badge, Button, Card, KeyValue, Screen, SectionTitle, StateView } from "../../src/components/ui";
import { SyncIndicator } from "../../src/components/SyncIndicator";
import { formatDate, formatNaira, statusTone, titleCase } from "../../src/lib/format";
import { colors, fontSize, spacing } from "../../src/theme/tokens";

interface OrderParty {
  id?: string;
  name?: string | null;
  phone?: string | null;
}

interface OrderItem {
  crop_name?: string | null;
  quantity?: number | null;
  unit?: string | null;
  unit_price?: number | null;
  subtotal?: number | null;
}

interface OrderDetail extends Omit<OrderSummary, "buyer" | "farmer"> {
  items?: OrderItem[];
  buyer?: OrderParty | null;
  farmer?: OrderParty | null;
  notes?: string | null;
  timeline?: TimelineEntry[];
  invoice?: Record<string, unknown> | null;
}

interface TimelineEntry {
  at?: string | null;
  created_at?: string | null;
  timestamp?: string | null;
  status?: string | null;
  label?: string | null;
  note?: string | null;
  actor?: string | null;
}

export default function OrderDetailScreen() {
  const { id } = useLocalSearchParams<{ id?: string }>();
  const router = useRouter();
  const [order, setOrder] = useState<OrderDetail | null>(null);
  const [timeline, setTimeline] = useState<TimelineEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    setError(null);
    try {
      const detail = await request<OrderDetail>(`/orders/${encodeURIComponent(id)}`);
      setOrder(detail);
      if (Array.isArray(detail.timeline)) {
        setTimeline(detail.timeline);
      } else {
        const events = await request<TimelineEntry[] | { items?: TimelineEntry[] }>(
          `/orders/${encodeURIComponent(id)}/timeline`,
        ).catch(() => [] as TimelineEntry[]);
        setTimeline(Array.isArray(events) ? events : events.items ?? []);
      }
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Could not load this order.");
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Screen refreshing={loading} onRefresh={() => void load()}>
      <SyncIndicator />
      <StateView
        loading={loading && !order}
        error={error}
        empty={!order}
        emptyMessage="This order could not be found."
        onRetry={() => void load()}
        retryLabel="Try again"
      >
        {order ? (
          <>
            <View style={styles.headerRow}>
              <Text style={styles.heading}>{order.order_number ?? order.id.slice(0, 8)}</Text>
              <Badge label={titleCase(order.status)} tone={statusTone(order.status)} />
            </View>

            <Card>
              <KeyValue label="Crop" value={order.crop_name ?? "—"} />
              <KeyValue
                label="Quantity"
                value={`${order.quantity ?? 0} ${order.unit ?? ""}`.trim() || "—"}
              />
              {order.quantity_kg ? <KeyValue label="Weight" value={`${order.quantity_kg} kg`} /> : null}
              <KeyValue label="Unit price" value={formatNaira(order.unit_price ?? null)} />
              <KeyValue label="Subtotal" value={formatNaira(order.subtotal ?? null)} />
              <KeyValue label="Logistics" value={formatNaira(order.logistics_fee ?? null)} />
              <KeyValue label="Platform fee" value={formatNaira(order.platform_fee ?? null)} />
              <KeyValue label="Total" value={formatNaira(order.total_amount ?? null)} />
              <KeyValue label="Payment" value={titleCase(order.payment_status)} />
            </Card>

            <SectionTitle>Parties</SectionTitle>
            <Card>
              <KeyValue label="Farmer" value={order.farmer?.name ?? "—"} />
              <KeyValue label="Buyer" value={order.buyer?.name ?? "—"} />
              <KeyValue label="Delivery address" value={order.delivery_address ?? "—"} />
              <KeyValue label="Needed by" value={formatDate(order.required_by ?? null)} />
              <KeyValue label="Created" value={formatDate(order.created_at ?? null)} />
            </Card>

            {order.items?.length ? (
              <>
                <SectionTitle>Items</SectionTitle>
                {order.items.map((item, index) => (
                  <Card key={`${item.crop_name ?? "item"}-${index}`}>
                    <KeyValue label="Crop" value={item.crop_name ?? "—"} />
                    <KeyValue
                      label="Quantity"
                      value={`${item.quantity ?? 0} ${item.unit ?? ""}`.trim() || "—"}
                    />
                    <KeyValue label="Unit price" value={formatNaira(item.unit_price ?? null)} />
                    <KeyValue label="Subtotal" value={formatNaira(item.subtotal ?? null)} />
                  </Card>
                ))}
              </>
            ) : null}

            <SectionTitle>Timeline</SectionTitle>
            {timeline.length === 0 ? (
              <Card>
                <Text style={styles.meta}>No status events recorded yet.</Text>
              </Card>
            ) : (
              timeline.map((event, index) => (
                <Card key={`${event.status ?? "event"}-${index}`}>
                  <View style={styles.headerRow}>
                    <Text style={styles.timelineTitle}>
                      {titleCase(event.status ?? event.label ?? "update")}
                    </Text>
                    <Text style={styles.meta}>
                      {formatDate(event.at ?? event.created_at ?? event.timestamp ?? null)}
                    </Text>
                  </View>
                  {event.note ? <Text style={styles.meta}>{event.note}</Text> : null}
                  {event.actor ? <Text style={styles.meta}>by {event.actor}</Text> : null}
                </Card>
              ))
            )}

            {order.is_demo ? (
              <Text style={styles.demoNote}>
                Demo order - seeded data, not a live transaction.
              </Text>
            ) : null}

            <Button title="Back to orders" variant="secondary" onPress={() => router.back()} />
          </>
        ) : null}
      </StateView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  headerRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, flexShrink: 1 },
  timelineTitle: { fontSize: fontSize.body, fontWeight: "700", color: colors.ink, flexShrink: 1 },
  meta: { fontSize: fontSize.caption, color: colors.muted, marginTop: spacing.xs },
  demoNote: { fontSize: fontSize.caption, color: colors.muted, marginTop: spacing.md, fontStyle: "italic" },
});
