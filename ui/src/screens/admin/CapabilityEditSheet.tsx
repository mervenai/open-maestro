import { useEffect, useRef, useState } from "react";
import { type AdminModelRow, type CapabilityPatch, usePatchCapability } from "../../api/adminModelsQueries";
import { ApiError, errorDetail } from "../../api/client";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";

/** The capability values the server accepts (`config/capabilities.py` Tier, CostLevel). */
const TIERS = ["fast", "standard", "premium", "reasoning"] as const;
const COST_LEVELS = ["low", "medium", "high"] as const;
const TRACKED_BY_GIT = "tracked_by_git";
const DRIFT = "drift";
const DRIFT_TEXT = "The file changed; the table was reloaded. Your edits are kept: Save again.";

type Field = "relative_cost" | "tier" | "cost_level" | "price_input_per_million" | "price_output_per_million";
type Draft = Record<Field, string>;
const PRICES = ["price_input_per_million", "price_output_per_million"] as const;

function draftOf(row: AdminModelRow): Draft {
  return {
    relative_cost: String(row.relative_cost),
    tier: row.tier,
    cost_level: row.cost_level,
    price_input_per_million: row.price_input_per_million == null ? "" : String(row.price_input_per_million),
    price_output_per_million: row.price_output_per_million == null ? "" : String(row.price_output_per_million),
  };
}

/** What: a non-negative finite number, else null ("" is not a number). */
function numberOf(text: string): number | null {
  const n = text.trim() === "" ? NaN : Number(text);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

/**
 * What: the PATCH body: only the fields the operator touched that differ from
 * the row (a field another writer changed meanwhile is never sent back), a
 * cleared price as null; `invalid` names a touched number that is not one.
 */
function patchOf(row: AdminModelRow, draft: Draft, touched: ReadonlySet<Field>): { patch: CapabilityPatch; invalid: string | null } {
  const before = draftOf(row);
  const patch: CapabilityPatch = {};
  const edited = (key: Field) => touched.has(key) && draft[key] !== before[key];
  if (edited("relative_cost")) {
    const n = numberOf(draft.relative_cost);
    if (n === null) return { patch, invalid: "Routing order must be a number of 0 or more." };
    patch.relative_cost = n;
  }
  if (edited("tier")) patch.tier = draft.tier;
  if (edited("cost_level")) patch.cost_level = draft.cost_level;
  for (const key of PRICES) {
    if (!row.prices_editable || !edited(key)) continue;
    const n = draft[key].trim() === "" ? null : numberOf(draft[key]);
    if (n === null && draft[key].trim() !== "") return { patch, invalid: "A price must be a number of 0 or more, or empty." };
    patch[key] = n;
  }
  return { patch, invalid: null };
}

/**
 * Why: MAE-292: tune a model's routing order, tier, cost level and (openai-sdk
 * rows) prices without hand-editing YAML.
 * What: a card under the table for one row: the five fields (prices read-only
 * where the runtime reports its own cost), a warning when the file has
 * comments (kept when the edit can be made in place, else removed; the
 * original stays in `capabilities.yaml.bak`), Save → PATCH with the file's
 * etag as `If-Match`, sending only the fields the operator changed. A 409
 * `tracked_by_git` offers "Overwrite the committed file" and resends with
 * `confirm_tracked` (offered before the first Save when the payload already
 * says the file is tracked); a 409 `drift` says the table was reloaded and the
 * edits are kept; other refusals show inline; a blank or negative number keeps
 * Save disabled. On open the card scrolls into view and its heading takes
 * focus (critique M4), so the click on Edit has a visible, announced result.
 * Test: `ModelsTable.test.tsx` (edit flow, focus, read-only prices, comments warning, tracked, drift, invalid number).
 */
export function CapabilityEditSheet({
  row,
  etag,
  hasComments,
  tracked: trackedFile = false,
  onClose,
}: {
  row: AdminModelRow;
  etag: string;
  hasComments: boolean;
  tracked?: boolean;
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.scrollIntoView({ block: "nearest" });
    heading.current?.focus();
  }, [row.id]);
  const [draft, setDraft] = useState<Draft>(() => draftOf(row));
  const [touched, setTouched] = useState<ReadonlySet<Field>>(() => new Set());
  const [confirmTracked, setConfirmTracked] = useState(false);
  const patch = usePatchCapability();
  const { patch: changes, invalid } = patchOf(row, draft, touched);
  const refusal = patch.error instanceof ApiError ? patch.error.code : null;
  const tracked = trackedFile || refusal === TRACKED_BY_GIT;
  const set = (key: Field) => (e: { target: { value: string } }) => {
    setDraft((d) => ({ ...d, [key]: e.target.value }));
    setTouched((t) => new Set(t).add(key));
    if (patch.isSuccess) patch.reset();
  };

  const save = () => {
    const body = confirmTracked ? { ...changes, confirm_tracked: true } : changes;
    patch.mutate(
      { id: row.id, etag, patch: body },
      {
        onSuccess: () => {
          setConfirmTracked(false);
          setTouched(new Set());
        },
      },
    );
  };

  return (
    <section className="card" aria-label={`Edit ${row.id}`} style={{ marginTop: 16 }}>
      <div className="card-title">
        <h2 ref={heading} tabIndex={-1}>
          Edit <CodeChip>{row.id}</CodeChip>
        </h2>
        <span className="muted small">writes the project .open-maestro/capabilities.yaml only</span>
      </div>
      <dl className="kv">
        <dt>
          <label htmlFor="cap-relative-cost">Routing order (relative cost)</label>
        </dt>
        <dd>
          <input id="cap-relative-cost" type="number" min={0} step="0.1" value={draft.relative_cost} onChange={set("relative_cost")} />{" "}
          <span className="muted small">the router's first sort key: lower is tried first</span>
        </dd>
        <dt>
          <label htmlFor="cap-tier">Tier</label>
        </dt>
        <dd>
          <select id="cap-tier" value={draft.tier} onChange={set("tier")}>
            {TIERS.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </dd>
        <dt>
          <label htmlFor="cap-cost-level">Cost level</label>
        </dt>
        <dd>
          <select id="cap-cost-level" value={draft.cost_level} onChange={set("cost_level")}>
            {COST_LEVELS.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </dd>
        <dt>
          <label htmlFor="cap-price-in">Input price (USD / M tokens)</label>
        </dt>
        <dd>
          <input
            id="cap-price-in"
            type="number"
            min={0}
            step="0.01"
            value={draft.price_input_per_million}
            onChange={set("price_input_per_million")}
            disabled={!row.prices_editable}
          />
        </dd>
        <dt>
          <label htmlFor="cap-price-out">Output price (USD / M tokens)</label>
        </dt>
        <dd>
          <input
            id="cap-price-out"
            type="number"
            min={0}
            step="0.01"
            value={draft.price_output_per_million}
            onChange={set("price_output_per_million")}
            disabled={!row.prices_editable}
          />
          {!row.prices_editable && (
            <div className="muted small" data-testid="prices-read-only">
              Read-only: this model's runtime reports its own cost.
            </div>
          )}
        </dd>
      </dl>
      {hasComments && (
        <p className="notice notice--warn small" role="note" style={{ marginTop: 12 }}>
          This file has comments. A value already in the file is replaced in place and the comments are kept; if the
          file cannot be edited in place it is rewritten without them. The original is kept as{" "}
          <CodeChip>capabilities.yaml.bak</CodeChip>.
        </p>
      )}
      {tracked && (
        <label className="check" style={{ marginTop: 12, display: "block" }}>
          <input
            type="checkbox"
            checked={confirmTracked}
            onChange={(e) => {
              setConfirmTracked(e.target.checked);
            }}
          />{" "}
          Overwrite the committed file (it is tracked by git)
        </label>
      )}
      {invalid && (
        <p className="err-line" data-testid="cap-invalid" style={{ marginTop: 12 }}>
          {invalid}
        </p>
      )}
      {patch.isError && (
        <p className="err-line" role="alert" style={{ marginTop: 12 }}>
          {refusal === DRIFT ? DRIFT_TEXT : errorDetail(patch.error)}
        </p>
      )}
      {patch.isSuccess && (
        <p className="small" role="status" style={{ marginTop: 12 }}>
          Saved{patch.data.changed ? "" : " (no change)"}.{" "}
          {patch.data.comments_preserved ? "Comments kept." : "The file was rewritten without its comments; the original is in capabilities.yaml.bak."}
        </p>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <Button
          variant="primary"
          onClick={save}
          disabled={patch.isPending || invalid !== null || Object.keys(changes).length === 0 || (tracked && !confirmTracked)}
        >
          {patch.isPending ? "Saving…" : "Save"}
        </Button>
        <Button variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
    </section>
  );
}
