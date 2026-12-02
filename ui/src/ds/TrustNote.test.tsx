import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TrustNote } from "./TrustNote";

/** MAE-207 (D-8): the header claim follows the console's runtime. */
describe("TrustNote", () => {
  it("keeps the local-only sentence on a local runtime", () => {
    render(<TrustNote dataHandling={{ runtime_kind: "local", providers: [] }} />);
    expect(screen.getByText(/Nothing leaves this machine/)).toBeInTheDocument();
  });

  it("names the provider on a paid runtime and drops the local claim", () => {
    render(<TrustNote dataHandling={{ runtime_kind: "paid", providers: ["Anthropic"] }} />);
    expect(
      screen.getByText("Prompts and files you select are sent to Anthropic under your own credentials."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Nothing leaves/)).not.toBeInTheDocument();
  });

  it("says 'may be sent' for every provider an unpinned console may call", () => {
    render(
      <TrustNote
        dataHandling={{ runtime_kind: "paid", providers: ["Anthropic", "Moonshot AI"], pinned: false }}
      />,
    );
    expect(
      screen.getByText(
        "Prompts and files you select may be sent to Anthropic and Moonshot AI under your own credentials.",
      ),
    ).toBeInTheDocument();
  });

  it("fails closed on an unknown runtime", () => {
    render(<TrustNote dataHandling={{ runtime_kind: "unknown", providers: [], pinned: true }} />);
    expect(screen.getByText("Runs with your own credentials; provider not determined.")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing leaves/)).not.toBeInTheDocument();
  });

  it("never reads local for a paid kind without a named provider", () => {
    render(<TrustNote dataHandling={{ runtime_kind: "paid", providers: [] }} />);
    expect(screen.queryByText(/Nothing leaves/)).not.toBeInTheDocument();
  });

  it("makes no locality claim before /api/project loads", () => {
    render(<TrustNote />);
    expect(screen.getByText("Runs with your own credentials; provider not determined.")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing leaves/)).not.toBeInTheDocument();
  });
});
