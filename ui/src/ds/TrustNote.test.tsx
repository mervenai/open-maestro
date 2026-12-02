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

  it("lists every provider an unpinned console may call", () => {
    render(<TrustNote dataHandling={{ runtime_kind: "paid", providers: ["Anthropic", "Moonshot AI"] }} />);
    expect(screen.getByText(/sent to Anthropic and Moonshot AI under/)).toBeInTheDocument();
  });

  it("makes no locality claim before /api/project loads", () => {
    render(<TrustNote />);
    expect(screen.getByText("Runs with your own credentials.")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing leaves/)).not.toBeInTheDocument();
  });
});
