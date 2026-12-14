import { describe, expect, it } from "vitest";
import { formatNaira, formatNumber, formatPercent, formatQuantity, initials, titleCase, truncate } from "@/lib/utils";

describe("formatting helpers", () => {
  it("formats naira without decimals for whole amounts", () => {
    expect(formatNaira(18000)).toContain("18,000");
    expect(formatNaira(null)).toBe("—");
  });

  it("compacts large naira values only when asked", () => {
    expect(formatNaira(2_500_000, { compact: true })).toBe("₦2.5m");
    expect(formatNaira(18_000, { compact: true })).toBe("₦18.0k");
    expect(formatNaira(5_500)).not.toContain("k");
  });

  it("formats quantities with a readable unit label", () => {
    expect(formatQuantity(200, "crate")).toBe("200 crate");
    expect(formatQuantity(1234.567, "bag_100")).toBe("1,234.57 bag 100");
    expect(formatQuantity(undefined, "kg")).toBe("—");
  });

  it("formats percentages and numbers defensively", () => {
    expect(formatPercent(0.842)).toBe("84%");
    expect(formatPercent(null)).toBe("—");
    expect(formatNumber(1234.5, 1)).toBe("1,234.5");
  });

  it("title-cases snake_case and kebab-case labels", () => {
    expect(titleCase("pending_review")).toBe("Pending Review");
    expect(titleCase("in-transit")).toBe("In Transit");
    expect(titleCase(null)).toBe("—");
  });

  it("builds initials and truncates long text", () => {
    expect(initials("Amina Yusuf")).toBe("AY");
    expect(initials(null)).toBe("?");
    expect(truncate("abcdef", 4)).toBe("abc…");
    expect(truncate("abc", 10)).toBe("abc");
  });
});
