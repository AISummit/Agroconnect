import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import type { User } from "@/lib/api/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: push, push, prefetch: vi.fn() }),
  usePathname: () => "/orders",
  useSearchParams: () => new URLSearchParams(),
}));

const farmer: User = { id: "u1", full_name: "Amina Yusuf", role: "farmer" };
let authState = {
  user: farmer as User | null,
  status: "authenticated" as "loading" | "authenticated" | "unauthenticated",
  hasPermission: (p: string): boolean => p === "listing:create",
};

vi.mock("@/lib/auth/auth-context", () => ({
  useAuth: () => authState,
}));

const { AuthGuard } = await import("@/components/auth-guard");

describe("AuthGuard", () => {
  it("renders children for an allowed role", () => {
    authState = { user: farmer, status: "authenticated", hasPermission: () => true };
    render(<AuthGuard roles={["farmer"]}><p>Secret dashboard</p></AuthGuard>);
    expect(screen.getByText("Secret dashboard")).toBeInTheDocument();
  });

  it("shows a role explanation instead of the page", () => {
    authState = { user: farmer, status: "authenticated", hasPermission: () => true };
    render(<AuthGuard roles={["admin"]}><p>Admin only</p></AuthGuard>);
    expect(screen.queryByText("Admin only")).not.toBeInTheDocument();
    expect(screen.getByText("Not available for your role")).toBeInTheDocument();
  });

  it("explains a missing permission", () => {
    authState = { user: farmer, status: "authenticated", hasPermission: () => false };
    render(<AuthGuard permission="admin:config"><p>Config</p></AuthGuard>);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
  });

  it("renders a loading state while the session is checked", () => {
    authState = { user: null, status: "loading", hasPermission: () => false };
    render(<AuthGuard><p>Content</p></AuthGuard>);
    expect(screen.queryByText("Content")).not.toBeInTheDocument();
  });
});
