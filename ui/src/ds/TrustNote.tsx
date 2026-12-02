import type { DataHandling } from "../api/types";
import { Icon } from "./Icon";

const LOCAL_TEXT = "Runs locally with your credentials. Nothing leaves this machine.";
const UNKNOWN_TEXT = "Runs with your own credentials.";

/** Why/What: "A", "A and B", "A, B and C". Test: TrustNote test with two providers. */
function joinProviders(providers: string[]): string {
  if (providers.length <= 1) return providers.join("");
  return `${providers.slice(0, -1).join(", ")} and ${providers[providers.length - 1]}`;
}

/** Why/What: the sentence for the console's runtime (MAE-207). Test: TrustNote tests. */
export function trustText(dataHandling: DataHandling | undefined): string {
  if (!dataHandling) return UNKNOWN_TEXT;
  if (dataHandling.runtime_kind === "local" || dataHandling.providers.length === 0) return LOCAL_TEXT;
  return `Prompts and files you select are sent to ${joinProviders(dataHandling.providers)} under your own credentials.`;
}

/**
 * Why: the header's data-handling promise must match the runtime: "Nothing
 * leaves this machine" is only true on a local runtime (MAE-207, D-8).
 * What: the `.trust-note` sentence from `/api/project`'s `data_handling`; a
 * neutral sentence until it loads (never a false local claim).
 * Test: ds test renders local, paid (one and two providers) and unknown.
 */
export function TrustNote({ dataHandling }: { dataHandling?: DataHandling }) {
  return (
    <div className="trust-note">
      <Icon name="lock" size={14} strokeWidth={2} />
      {trustText(dataHandling)}
    </div>
  );
}
