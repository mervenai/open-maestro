import { useState } from "react";
import { ApiError, errorDetail } from "../../api/client";
import { SETTINGS_ERRORS, useConsoleSettings, useSaveDefaultModel, type ConsoleSettings } from "../../api/consoleSettingsQueries";
import { useModels } from "../../api/runQueries";
import { Button } from "../../ds/Button";
import { showToast } from "../../ds/toastStore";

/** DN-e3.1 card text (MAE-290 AC7): the default is a pin, and what it bypasses. */
export const PIN_TEXT =
  "Pins every step: chain, critic and swarm, and bypasses the cost ceiling, prefer-local and quota skipping. Clear it to let the router choose.";
/** The select's "no default" option value. */
const NONE = "";

/** Why/What: one sentence per refusal code (server `detail` for the rest). Test: DefaultModelCard.test. */
function refusalText(err: unknown): string {
  const code = err instanceof ApiError ? err.code : null;
  switch (code) {
    case SETTINGS_ERRORS.PINNED_BY_FLAG:
      return "This console was started with --model, which wins; restart it without --model to change the default here.";
    case SETTINGS_ERRORS.RUN_IN_PROGRESS:
      return "A run is active in this project; save the default when it finishes.";
    case SETTINGS_ERRORS.DRIFT:
    case SETTINGS_ERRORS.PRECONDITION_REQUIRED:
      return "console.yaml changed since this page read it; the current value is reloaded, check it and save again.";
    case SETTINGS_ERRORS.TRACKED_BY_GIT:
      return "console.yaml is committed to git; saving would change the committed file.";
    case SETTINGS_ERRORS.USE_MODEL_ID:
      return "Choose a model id from the catalogue, not an alias or a runtime identifier.";
    case SETTINGS_ERRORS.UNKNOWN_PIN:
      return "That model is not in the catalogue.";
    default:
      return errorDetail(err);
  }
}

/** Why/What: where the current default came from, in words. Test: DefaultModelCard.test. */
function sourceText(s: ConsoleSettings): string {
  if (s.source === "cli") return "Set by --model when this console started; it wins over the saved default.";
  if (s.source === "file") return `Saved in ${s.file}.`;
  return "No default: the router chooses a model for each step.";
}

/**
 * Owner: S1 (MAE-290, DN-e3.1).
 * Why: the operator sets the console's default model without a restart or `--model`.
 * What: the current default, its runtime and source; a catalogue select and
 * Save (disabled with the reason when `--model` set it); each refusal shown
 * inline and as a toast; a committed console.yaml offers an explicit overwrite.
 * Test: `DefaultModelCard.test.tsx`; e2e `admin-default-model.spec.ts`.
 */
export function DefaultModelCard() {
  const settings = useConsoleSettings();
  const models = useModels();
  const save = useSaveDefaultModel();
  const [choice, setChoice] = useState<string | null>(null);

  if (settings.isPending) return <p className="loading">Loading the default model…</p>;
  if (settings.isError) {
    return (
      <div className="notice notice--warn" role="alert">
        Could not read the console settings: {errorDetail(settings.error)}
      </div>
    );
  }
  const s = settings.data;
  const pinnedByFlag = s.source === "cli";
  const current = s.default_model ?? NONE;
  const selected = choice ?? current;
  const options = models.data?.models ?? [];
  const tracked = save.error instanceof ApiError && save.error.code === SETTINGS_ERRORS.TRACKED_BY_GIT;

  const submit = (confirmTracked = false) => {
    const body = { default_model: selected === NONE ? null : selected, ...(confirmTracked ? { confirm_tracked: true } : {}) };
    save.mutate(
      { body, etag: s.etag },
      {
        onSuccess: (next) => {
          setChoice(null);
          showToast(next.default_model ? `Default model ${next.default_model} · saved to ${next.file}` : `Default model cleared · ${next.file}`);
        },
        onError: (err) => {
          showToast(refusalText(err));
        },
      },
    );
  };

  return (
    <section className="card section-gap" aria-labelledby="default-model-title">
      <div className="card-title" id="default-model-title">
        Default model
      </div>
      <p className="small" data-testid="default-model-current">
        <b>{s.default_model ?? "none"}</b>
        {s.derived_runtime ? <span className="muted"> · runtime {s.derived_runtime}</span> : null}
      </p>
      <p className="small muted" data-testid="default-model-source">
        {sourceText(s)}
      </p>
      <p className="small">{PIN_TEXT}</p>
      <div className="row section-gap">
        <div style={{ minWidth: 220 }}>
          <label className="field" htmlFor="default-model-select">
            Model
          </label>
          <select
            id="default-model-select"
            value={selected}
            disabled={pinnedByFlag}
            aria-describedby={pinnedByFlag ? "default-model-flag" : undefined}
            onChange={(e) => {
              setChoice(e.target.value);
              save.reset();
            }}
          >
            <option value={NONE}>none (the router chooses)</option>
            {s.default_model && !options.some((m) => m.id === s.default_model) ? <option value={s.default_model}>{s.default_model}</option> : null}
            {options.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id} · {m.runtime}
                {m.available ? "" : " (unavailable)"}
              </option>
            ))}
          </select>
        </div>
        <span className="spacer" />
        <Button
          variant="primary"
          disabled={pinnedByFlag || save.isPending || selected === current}
          onClick={() => {
            submit();
          }}
        >
          Save
        </Button>
      </div>
      {pinnedByFlag ? (
        <p className="small muted" id="default-model-flag">
          Set by --model: restart the console without --model to change it here.
        </p>
      ) : null}
      {save.isError ? (
        <div className="notice notice--warn section-gap" role="alert">
          {refusalText(save.error)}
          {tracked ? (
            <>
              {" "}
              <Button
                size="sm"
                onClick={() => {
                  submit(true);
                }}
              >
                Overwrite the committed file
              </Button>
            </>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
