import { useState } from "react";
import { Link } from "react-router";
import { useResolveInteraction } from "../api/runQueries";
import type { PendingInteraction } from "../api/runTypes";
import { Button } from "../ds/Button";
import { CodeChip } from "../ds/CodeChip";
import { shortId } from "../lib/format";
import { useConsoleStore } from "../state/store";

function initialValue(i: PendingInteraction): unknown {
  if (i.kind === "checkbox") return Array.isArray(i.default) ? i.default.filter((v): v is string => typeof v === "string") : [];
  if (i.kind === "select") return typeof i.default === "string" ? i.default : (i.choices[0]?.value ?? "");
  if (i.kind === "text") return typeof i.default === "string" ? i.default : "";
  return null;
}

/**
 * Why: MAE-128: a UI-started turn never stalls on terminal input; WebIO's
 * confirm / select / checkbox / text prompts become cards in the Inbox and
 * on Run detail.
 * What: renders the prompt with the right control (confirm → Yes/No;
 * select → radio group; checkbox → checkboxes; text → input) and posts
 * `{value}` to `/api/interactions/{id}`; on success the card leaves the store.
 * Test: Inbox.test "mid-turn interactions" posts `{value:false}` for No.
 */
export function PendingInteractionCard({ interaction: i, showRun = true }: { interaction: PendingInteraction; showRun?: boolean }) {
  const resolve = useResolveInteraction();
  const [value, setValue] = useState<unknown>(() => initialValue(i));
  const titleId = `ia-${i.id}`;

  const send = (v: unknown) => {
    resolve.mutate(
      { id: i.id, value: v },
      {
        onSuccess: () => {
          useConsoleStore.getState().removeInteraction(i.id);
        },
      },
    );
  };

  return (
    <article className="interaction-card" aria-labelledby={titleId}>
      <div className="row">
        <CodeChip>{i.kind}</CodeChip>
        {i.key && <CodeChip>{i.key}</CodeChip>}
        {showRun && i.runId && (
          <span className="small muted">
            from run{" "}
            <Link className="mono-text" to={`/runs/${i.runId}`}>
              {shortId(i.runId)}
            </Link>
          </span>
        )}
      </div>
      <p className="q" id={titleId}>
        {i.message}
      </p>
      {i.kind === "confirm" ? (
        <div className="row">
          <Button variant="primary" size="sm" disabled={resolve.isPending} onClick={() => { send(true); }}>
            Yes
          </Button>
          <Button size="sm" disabled={resolve.isPending} onClick={() => { send(false); }}>
            No
          </Button>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(value);
          }}
        >
          {i.kind === "select" && (
            <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="visually-hidden">{i.message}</legend>
              {i.choices.map((c) => (
                <label key={c.value} className="check" style={{ display: "flex" }}>
                  <input type="radio" name={`ia-${i.id}`} value={c.value} checked={value === c.value} onChange={() => { setValue(c.value); }} /> {c.label}
                </label>
              ))}
            </fieldset>
          )}
          {i.kind === "checkbox" && (
            <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="visually-hidden">{i.message}</legend>
              {i.choices.map((c) => {
                const list = Array.isArray(value) ? (value as string[]) : [];
                return (
                  <label key={c.value} className="check" style={{ display: "flex" }}>
                    <input
                      type="checkbox"
                      checked={list.includes(c.value)}
                      onChange={(e) => {
                        setValue(e.target.checked ? [...list, c.value] : list.filter((v) => v !== c.value));
                      }}
                    />{" "}
                    {c.label}
                  </label>
                );
              })}
            </fieldset>
          )}
          {i.kind === "text" && (
            <>
              <label className="field visually-hidden" htmlFor={`ia-in-${i.id}`}>
                Answer
              </label>
              <input id={`ia-in-${i.id}`} type="text" value={typeof value === "string" ? value : ""} onChange={(e) => { setValue(e.target.value); }} />
            </>
          )}
          <div className="row section-gap">
            <Button type="submit" variant="primary" size="sm" disabled={resolve.isPending}>
              Submit
            </Button>
          </div>
        </form>
      )}
      {resolve.isError && (
        <p className="err-line" role="alert" style={{ marginTop: 8 }}>
          Could not send the answer; it may already be resolved.
        </p>
      )}
    </article>
  );
}
