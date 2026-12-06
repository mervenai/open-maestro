import { useState } from "react";
import { ApiError, errorDetail } from "../../api/client";
import {
  SETTINGS_ERRORS,
  useConsoleSettings,
  useSaveDefaultModel,
  type ConsoleSettings,
} from "../../api/consoleSettingsQueries";
import { useModels } from "../../api/runQueries";
import { Button } from "../../ds/Button";
import { showToast } from "../../ds/toastStore";

/** DN-e3.1 card text (MAE-290 AC7): the default is a pin, and what it bypasses. */
export const PIN_TEXT =
  "Pins every step: chain, critic and swarm, and bypasses the cost ceiling, prefer-local and quota skipping. Clear it to let the router choose.";
/** Critique #9: a resumed Run detail follow-up keeps its source run's model (one conversation, one model). */
export const FOLLOW_UP_TEXT =
  "A follow-up that resumes an earlier run keeps that run's model.";
/** The select's "no default" option value. */
const NONE = "";
/** Why a catalogue model cannot be chosen: its runtime is not installed, so every unpinned launch would fail. */
const UNAVAILABLE = " (unavailable: its runtime is not installed)";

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
    case SETTINGS_ERRORS.STALE_FILE:
      return "console.yaml was changed on disk; the current values are reloaded, check them and confirm to overwrite.";
    case SETTINGS_ERRORS.INVALID_FILE:
      return "console.yaml is not valid YAML; the current values are reloaded, confirm to replace it.";
    default:
      return errorDetail(err);
  }
}

/** Why/What: where the current default came from, in words. Test: DefaultModelCard.test. */
function sourceText(s: ConsoleSettings): string {
  if (s.source === "cli")
    return "Set by --model when this console started; it wins over the saved default.";
  if (s.source === "file") return `Saved in ${s.file}.`;
  return "No default: the router chooses a model for each step.";
}

/**
 * Owner: S1 (MAE-290, DN-e3.1).
 * Why: the operator sets the console's default model without a restart or `--model`.
 * What: the current default, its runtime and source; a catalogue select
 * (models whose runtime is not installed are disabled, except on a scripted
 * console, which serves any model) and Save (disabled with the reason when
 * `--model` set it); a console.yaml changed on disk (`stale`) or not valid
 * (`file_state: invalid`) is shown and Save then asks for an explicit
 * confirmation; each refusal is shown inline (a toast only on success); a
 * committed console.yaml offers an explicit overwrite.
 * Test: `DefaultModelCard.test.tsx`; e2e `admin-default-model.spec.ts`.
 */
export function DefaultModelCard() {
  const settings = useConsoleSettings();
  const models = useModels();
  const save = useSaveDefaultModel();
  const [choice, setChoice] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  if (settings.isPending)
    return <p className="loading">Loading the default model…</p>;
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
  const anyModel = models.data?.consoleDefault.runtime === "scripted"; // the script serves any model
  const tracked =
    save.error instanceof ApiError &&
    save.error.code === SETTINGS_ERRORS.TRACKED_BY_GIT;
  const invalid = s.file_state === "invalid";
  const needsConfirm = s.stale || invalid;

  const submit = (confirmTracked = false) => {
    // `tracked_by_git` is checked after `stale_file`/`invalid_file`, so its retry was already confirmed.
    const confirmed = confirming || confirmTracked;
    const body = {
      default_model: selected === NONE ? null : selected,
      ...(confirmTracked ? { confirm_tracked: true } : {}),
      ...(confirmed && s.stale ? { confirm_overwrite: true } : {}),
      ...(confirmed && invalid ? { confirm_replace: true } : {}),
    };
    save.mutate(
      { body, etag: s.etag },
      {
        onSuccess: (next) => {
          setChoice(null);
          setConfirming(false);
          showToast(
            next.default_model
              ? `Default model ${next.default_model} · saved to ${next.file}`
              : `Default model cleared · ${next.file}`,
          );
        },
        onError: () => {
          setConfirming(false);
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
        {s.derived_runtime ? (
          <span className="muted"> · runtime {s.derived_runtime}</span>
        ) : null}
      </p>
      <p className="small muted" data-testid="default-model-source">
        {sourceText(s)}
      </p>
      <p className="small">{PIN_TEXT}</p>
      <p className="small muted">{FOLLOW_UP_TEXT}</p>
      {s.stale && !pinnedByFlag ? (
        <div
          className="notice notice--warn section-gap"
          data-testid="default-model-stale"
        >
          {s.file} changed on disk: {s.file_default ?? "none"}. Restart to
          apply, or Save to overwrite.
        </div>
      ) : null}
      {invalid && !pinnedByFlag ? (
        <div
          className="notice notice--warn section-gap"
          data-testid="default-model-invalid"
        >
          {s.file} is not valid YAML; saving replaces it (a .bak is kept).
        </div>
      ) : null}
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
              setConfirming(false);
              save.reset();
            }}
          >
            <option value={NONE}>none (the router chooses)</option>
            {s.default_model &&
            !options.some((m) => m.id === s.default_model) ? (
              <option value={s.default_model}>{s.default_model}</option>
            ) : null}
            {options.map((m) => {
              const blocked =
                !m.available && !anyModel && m.id !== s.default_model;
              return (
                <option key={m.id} value={m.id} disabled={blocked}>
                  {m.id} · {m.runtime}
                  {m.available ? "" : UNAVAILABLE}
                </option>
              );
            })}
          </select>
        </div>
        <span className="spacer" />
        <Button
          variant="primary"
          disabled={
            pinnedByFlag ||
            save.isPending ||
            confirming ||
            (selected === current && !needsConfirm)
          }
          onClick={() => {
            if (needsConfirm) setConfirming(true);
            else submit();
          }}
        >
          Save
        </Button>
      </div>
      {confirming ? (
        <div
          className="notice notice--warn section-gap"
          role="group"
          aria-label="Confirm overwrite"
        >
          {s.stale
            ? `Overwrite ${s.file}, which now says ${s.file_default ?? "none"}?`
            : `Replace the invalid ${s.file}?`}{" "}
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              submit();
            }}
          >
            {s.stale ? "Overwrite the file on disk" : "Replace the file"}
          </Button>{" "}
          <Button
            size="sm"
            onClick={() => {
              setConfirming(false);
            }}
          >
            Cancel
          </Button>
        </div>
      ) : null}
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
