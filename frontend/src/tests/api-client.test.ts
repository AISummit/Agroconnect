import { describe, expect, it } from "vitest";
import { ApiError, buildQuery, parseErrorEnvelope, toApiError } from "@/lib/api/client";

describe("api client helpers", () => {
  it("builds a query string and skips empty values", () => {
    expect(buildQuery({ q: "tomato", page: 2, state: "", grade: undefined, sort: null })).toBe("?q=tomato&page=2");
  });

  it("repeats array parameters", () => {
    expect(buildQuery({ status: ["open", "matched"] })).toBe("?status=open&status=matched");
  });

  it("parses the canonical error envelope", () => {
    const parsed = parseErrorEnvelope({
      error: { code: "not_found", message: "Listing not found", details: { id: "x" }, request_id: "req-1" },
    });
    expect(parsed.code).toBe("not_found");
    expect(parsed.message).toBe("Listing not found");
    expect(parsed.requestId).toBe("req-1");
  });

  it("falls back to the detail field", () => {
    expect(parseErrorEnvelope({ detail: "Forbidden" }).message).toBe("Forbidden");
  });

  it("builds an ApiError with status helpers", () => {
    const err = toApiError(404, { error: { code: "not_found", message: "Missing" } }, "fallback");
    expect(err).toBeInstanceOf(ApiError);
    expect(err.isNotFound).toBe(true);
    expect(err.message).toBe("Missing");
    expect(err.code).toBe("not_found");
  });

  it("marks transport failures as unavailable", () => {
    const err = new ApiError({ status: 0, message: "offline" });
    expect(err.isNetwork).toBe(true);
    expect(err.isUnavailable).toBe(true);
  });
});
