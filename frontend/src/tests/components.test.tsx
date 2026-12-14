import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Pagination } from "@/components/ui/pagination";
import { EmptyState } from "@/components/ui/empty-state";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";
import { ListingCard } from "@/components/domain/listing-card";
import type { Listing } from "@/lib/api/types";

const listing: Listing = {
  id: "11111111-1111-1111-1111-111111111111",
  reference: "LST-TEST001",
  farmer_id: "f1",
  crop_id: "c1",
  crop_name: "Tomato",
  crop_variety: "Roma",
  quantity: 200,
  unit: "crate",
  quantity_kg: 4000,
  unit_price: 18000,
  quality_grade: "B",
  status: "active",
  state: "Kwara",
  lga: "Asa",
  is_demo: true,
  farmer: { full_name: "Amina Yusuf", reliability_score: 0.92, verification_status: "verified" },
};

describe("status badge", () => {
  it("renders a readable label for a status", () => {
    render(<StatusBadge status="pending_review" />);
    expect(screen.getByText("Pending Review")).toBeInTheDocument();
  });

  it("uses a danger tone for rejected status", () => {
    render(<StatusBadge status="rejected" />);
    expect(screen.getByText("Rejected")).toHaveClass("text-danger");
  });

  it("renders custom badge content", () => {
    render(<Badge tone="success">Verified</Badge>);
    expect(screen.getByText("Verified")).toHaveClass("bg-accent-soft");
  });
});

describe("pagination", () => {
  it("shows the visible range and disables previous on page one", () => {
    const onChange = vi.fn();
    render(<Pagination page={1} pages={3} total={30} perPage={10} onChange={onChange} />);
    expect(screen.getByText(/Showing/)).toHaveTextContent("1–10");
    const previous = screen.getByRole("button", { name: /previous/i });
    expect(previous).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /next/i }));
    expect(onChange).toHaveBeenCalledWith(2);
  });

  it("renders nothing without pages", () => {
    const { container } = render(<Pagination page={1} pages={0} total={0} onChange={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("empty state", () => {
  it("announces itself and renders an action", () => {
    render(<EmptyState title="No listings" description="Create one to begin." action={<Button>Create</Button>} />);
    expect(screen.getByRole("status")).toHaveTextContent("No listings");
    expect(screen.getByRole("button", { name: "Create" })).toBeInTheDocument();
  });
});

describe("modal", () => {
  it("traps the dialog semantics and closes on Escape", async () => {
    const onClose = vi.fn();
    render(
      <Modal open onClose={onClose} title="Confirm action">
        <p>Body</p>
      </Modal>,
    );
    const dialog = screen.getByRole("dialog", { name: "Confirm action" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
  });

  it("does not render when closed", () => {
    render(
      <Modal open={false} onClose={() => {}} title="Hidden">
        <p>Body</p>
      </Modal>,
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("listing card", () => {
  it("shows crop, price, quantity and withdrawal link", () => {
    render(<ListingCard listing={listing} />);
    expect(screen.getByText(/Tomato/)).toBeInTheDocument();
    expect(screen.getByText(/200 crate/)).toBeInTheDocument();
    expect(screen.getByText(/18,000/)).toBeInTheDocument();
    expect(screen.getByText("Demo data")).toBeInTheDocument();
    expect(screen.getAllByRole("link")[0]).toHaveAttribute("href", `/marketplace/${listing.id}`);
  });
});
