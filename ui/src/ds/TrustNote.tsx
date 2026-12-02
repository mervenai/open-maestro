import type { DataHandling } from "../api/types";
import { Icon } from "./Icon";

const LOCAL_TEXT = "Runs locally with your credentials. Nothing leaves this machine.";
const UNKNOWN_TEXT = "Runs with your own credentials; provider not determined.";

/** Why/What: "A", "A and B", "A, B and C". Test: TrustNote test with two providers. */
function joinProviders(providers: string[]): string {
  if (providers.length <= 1) return providers.join("");
  return `${providers.slice(0, -1).join(", ")} and ${providers[providers.length - 1]}`;
}

/** Why/What: the sentence for the console's runtime (MAE-207). Test: TrustNote tests. */
function trustText(dataHandling: DataHandling | undefined): string {
  if (!dataHandling) return UNKNOWN_TEXT;
  if (dataHandling.runtime_kind === "local") return LOCAL_TEXT;
  // Fail closed: "unknown", or "paid" without a named provider, never reads local.
  if (dataHandling.runtime_kind !== "paid" || dataHandling.providers.length === 0) return UNKNOWN_TEXT;
  // Unpinned: the router picks per turn, so a given turn may reach any of them.
  const verb = dataHandling.pinned === false ? "may be sent" : "are sent";
  return `Prompts and files you select ${verb} to ${joinProviders(dataHandling.providers)} under your own credentials.`;
}

/**
 * Why: the header's data-handling promise must match the runtime: "Nothing
 * leaves this machine" is only true on a local runtime (MAE-207, D-8).
 * What: the `.trust-note` sentence from `/api/project`'s `data_handling`; a
 * neutral sentence until it loads or when the provider is unknown (never a
 * false local claim); "may be sent" when the console is unpinned.
 * Test: ds test renders local, paid (pinned, unpinned) and unknown.
 */
export function TrustNote({ dataHandling }: { dataHandling?: DataHandling }) {
  return (
    <div className="trust-note">
      <Icon name="lock" size={14} strokeWidth={2} />
      {trustText(dataHandling)}
    </div>
  );
}
