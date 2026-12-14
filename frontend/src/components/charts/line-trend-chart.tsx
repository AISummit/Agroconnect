"use client";

import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatNumber } from "@/lib/utils";

export interface TrendPoint {
  label: string;
  value: number;
  secondary?: number | null;
}

export function LineTrendChart({
  data,
  height = 260,
  valueLabel = "Value",
  secondaryLabel,
  unit,
}: {
  data: TrendPoint[];
  height?: number;
  valueLabel?: string;
  secondaryLabel?: string;
  unit?: string;
}) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--line)" />
        <XAxis dataKey="label" tick={{ fontSize: 12, fill: "var(--muted)" }} interval="preserveStartEnd" minTickGap={24} />
        <YAxis
          tick={{ fontSize: 12, fill: "var(--muted)" }}
          width={64}
          tickFormatter={(value: number) => formatNumber(value, 0)}
          label={unit ? { value: unit, angle: -90, position: "insideLeft", style: { fontSize: 11, fill: "var(--muted)" } } : undefined}
        />
        <Tooltip
          formatter={(value) => formatNumber(Number(value), 2)}
          contentStyle={{ borderRadius: 12, borderColor: "var(--line)", fontSize: 13 }}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Line type="monotone" dataKey="value" name={valueLabel} stroke="#14532d" strokeWidth={2.5} dot={false} activeDot={{ r: 4 }} />
        {secondaryLabel ? (
          <Line type="monotone" dataKey="secondary" name={secondaryLabel} stroke="#b45309" strokeWidth={2} strokeDasharray="5 4" dot={false} />
        ) : null}
      </LineChart>
    </ResponsiveContainer>
  );
}
