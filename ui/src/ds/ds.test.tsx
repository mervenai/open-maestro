import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { buttonClass } from "./buttonClass";
import { CountBadge } from "./CountBadge";
import { DataTable } from "./DataTable";
import { DemoBanner } from "./DemoBanner";
import { StatusBadge } from "./StatusBadge";
import { applyTheme, readStoredTheme } from "./theme";

describe("design system", () => {
  it("buttonClass composes variant and size", () => {
    expect(buttonClass()).toBe("btn");
    expect(buttonClass({ variant: "primary", size: "sm" })).toBe("btn btn--primary btn--sm");
  });

  it("CountBadge lights only when non-zero", () => {
    const { rerender } = render(<CountBadge count={0} />);
    expect(screen.getByText(", 0 pending").parentElement).not.toHaveClass("is-lit");
    rerender(<CountBadge count={2} />);
    expect(screen.getByText(", 2 pending").parentElement).toHaveClass("is-lit");
  });

  it("StatusBadge humanizes the status and keeps the modifier class", () => {
    render(<StatusBadge status="in_progress" />);
    expect(screen.getByText("in progress")).toHaveClass("status-badge--in_progress");
  });

  it("DemoBanner renders only in demo mode", () => {
    const { rerender } = render(<DemoBanner demo={false} />);
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    rerender(<DemoBanner demo />);
    expect(screen.getByRole("note")).toHaveTextContent("DEMO");
  });

  it("DataTable renders rows, the current row and an empty state", () => {
    const rows = [
      { id: "a", n: 1 },
      { id: "b", n: 2 },
    ];
    const cols = [
      { key: "id", header: "Id", cell: (r: (typeof rows)[number]) => r.id },
      { key: "n", header: "N", numeric: true, cell: (r: (typeof rows)[number]) => r.n },
    ];
    const { rerender } = render(<DataTable caption="Things" columns={cols} rows={rows} rowKey={(r) => r.id} isCurrent={(r) => r.id === "b"} />);
    const table = screen.getByRole("table", { name: "Things" });
    expect(table.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(screen.getByText("b").closest("tr")).toHaveClass("is-current");
    expect(screen.getByRole("columnheader", { name: "N" })).toHaveClass("num");
    rerender(<DataTable caption="Things" columns={cols} rows={[]} rowKey={(r) => r.id} empty="No things" />);
    expect(screen.getByText("No things")).toBeInTheDocument();
  });

  it("theme persists and survives unknown stored values", () => {
    applyTheme("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(readStoredTheme()).toBe("dark");
    window.localStorage.setItem("maestro-console-theme", "purple");
    expect(readStoredTheme()).toBeNull();
  });
});
