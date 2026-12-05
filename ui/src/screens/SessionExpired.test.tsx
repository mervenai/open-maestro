import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SessionExpired } from "./SessionExpired";

const REOPEN_KEY = "maestro.reopenAt"; // and a 30 s window, as in SessionExpired.tsx

describe("SessionExpired (MAE-274)", () => {
  it("offers Reopen console at / first and the relaunch advice second", () => {
    render(<SessionExpired />);
    expect(screen.getByRole("heading", { name: "Session expired", level: 1 })).toBeInTheDocument();
    const reopen = screen.getByRole("link", { name: "Reopen console" });
    expect(reopen).toHaveAttribute("href", "/");
    const advice = screen.getByText(/If that does not work/);
    expect(advice).toHaveTextContent("maestro --ui");
    // Reopen comes before the relaunch advice in reading order.
    expect(reopen.compareDocumentPosition(advice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("remembers the click, so a reopen that lands here again is recognised", () => {
    render(<SessionExpired />);
    fireEvent.click(screen.getByRole("link", { name: "Reopen console" }));
    expect(Number(window.sessionStorage.getItem(REOPEN_KEY))).toBeGreaterThan(0);
  });

  it("states that a fresh launch URL is needed when the reopen just failed (no cookie)", () => {
    window.sessionStorage.setItem(REOPEN_KEY, String(Date.now() - 1_000));
    render(<SessionExpired />);
    expect(screen.getByText(/a fresh launch URL is needed/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("maestro --ui");
    expect(screen.queryByRole("link", { name: "Reopen console" })).toBeNull();
  });

  it("offers Reopen again once an old click has expired", () => {
    window.sessionStorage.setItem(REOPEN_KEY, String(Date.now() - 30_001));
    render(<SessionExpired />);
    expect(screen.getByRole("link", { name: "Reopen console" })).toBeInTheDocument();
  });
});
