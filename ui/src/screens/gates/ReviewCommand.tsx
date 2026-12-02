import { useState } from "react";
import { useModels } from "../../api/runQueries";
import { Button } from "../../ds/Button";
import { reviewCommand } from "./gateText";

type CopyState = "idle" | "copied" | "failed";

/**
 * Why: DN-e2-7: persona reviews are read-only in e2; the console shows the
 * exact `maestro --review` command to run in a terminal, with what it costs,
 * and never starts one itself.
 * What: a model select (from `GET /api/models`, defaulting to the console's
 * `--model` pin, else the first model) that sets `--runtime`/`--model`, the
 * command in a read-only box, a Copy button (clipboard; on failure it says to
 * select the text) and the cost note. The heading says whether the gate
 * passed on these bytes.
 * Test: GatesReview.test "shows the review command with the cost note".
 */
export function ReviewCommand({ doc, gatePassed }: { doc: string; gatePassed: boolean }) {
  const models = useModels();
  const list = models.data?.models ?? [];
  const pinned = models.data?.consoleDefault.model ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const [copy, setCopy] = useState<CopyState>("idle");
  const modelId = picked ?? (pinned && list.some((m) => m.id === pinned) ? pinned : (list[0]?.id ?? null));
  const runtime = list.find((m) => m.id === modelId)?.runtime ?? null;
  const command = reviewCommand(doc, runtime, modelId);

  const copyCommand = () => {
    const done = (state: CopyState) => () => {
      setCopy(state);
    };
    if (typeof navigator === "undefined" || !("clipboard" in navigator)) {
      setCopy("failed");
      return;
    }
    navigator.clipboard.writeText(command).then(done("copied"), done("failed"));
  };

  return (
    <section className="card section-gap" aria-labelledby="review-cmd-title">
      <div className="card-title">
        <h2 id="review-cmd-title">Run review</h2>
      </div>
      <p className="small" style={{ marginTop: 0 }}>
        {gatePassed
          ? "The review gate passed on these bytes. Run it again after the doc changes."
          : "The review gate has not passed on these bytes. Run the personas from a terminal in the project:"}
      </p>
      {list.length > 0 && (
        <label className="field small">
          Model
          <select
            value={modelId ?? ""}
            onChange={(e) => {
              setPicked(e.target.value);
              setCopy("idle");
            }}
          >
            {list.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name} · {m.runtime}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "flex-start" }}>
        <code className="review-command" aria-label="Review command">
          {command}
        </code>
        <Button size="sm" onClick={copyCommand}>
          {copy === "copied" ? "Copied" : "Copy"}
        </Button>
      </div>
      {copy === "failed" && (
        <p className="err-line small" role="alert">
          Could not copy; select the command and copy it by hand.
        </p>
      )}
      <p className="small muted" style={{ marginBottom: 0 }}>
        Cost: the review seats three persona agents (blind-reader, fidelity, quote-context) on the chosen model, up to 24 turns each, and takes minutes. It
        spends tokens on that runtime and records the result in the gate ledger. The console does not start reviews (DN-e2-7).
      </p>
    </section>
  );
}
