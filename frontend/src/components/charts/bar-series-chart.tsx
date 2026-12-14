"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { formatNumber } from "@/lib/utils";

export function BarSeriesChart({
  data,
  height = 260,
  valueLabel = "Value",
  unit,
  color = "#22c55e",
}: {
  data: { label: string; value: number }[];
  height?: number;
  valueLabel?: string;
  unit?: string;
  color?: string;
}) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="var(--line)" vertical={false} />
        <XAxis dataKey="label" tick={{ fontSize: 12, fill: "var(--muted)" }} interval={0} angle={data.length > 6 ? -25 : 0} textAnchor={data.length > 6 ? "end" : "middle"} height={data.length > 6 ? 60 : 30} />
        <YAxis tick={{ fontSize: 12, fill: "var(--muted)" }} width={64} tickFormatter={(value: number) => formatNumber(value, 0)} />
        <Tooltip
          formatter={(value) => [`${formatNumber(Number(value), 2)}${unit ? ` ${unit}` : ""}`, valueLabel]}
          contentStyle={{ borderRadius: 12, borderColor: "var(--line)", fontSize: 13 }}
        />
        <Bar dataKey="value" name={valueLabel} fill={color} radius={[6, 6, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}
