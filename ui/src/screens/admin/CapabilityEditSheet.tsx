import { useState } from "react";
import { type AdminModelRow, type CapabilityPatch, usePatchCapability } from "../../api/adminModelsQueries";
import { ApiError, errorDetail } from "../../api/client";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";

/** The capability values the server accepts (`config/capabilities.py` Tier, CostLevel). */
const TIERS = ["fast", "standard", "premium", "reasoning"] as const;
const COST_LEVELS = ["low", "medium", "high"] as const;
const TRACKED_BY_GIT = "tracked_by_git";

type Draft = Record<"relative_cost" | "tier" | "cost_level" | "price_input_per_million" | "price_output_per_million", string>;

function draftOf(row: AdminModelRow): Draft {
  return {
    relative_cost: String(row.relative_cost),
    tier: row.tier,
    cost_level: row.cost_level,
    price_input_per_million: row.price_input_per_million == null ? "" : String(row.price_input_per_million),
    price_output_per_million: row.price_output_per_million == null ? "" : String(row.price_output_per_million),
  };
}

/** What: the PATCH body: only the fields that differ from the row (a cleared price is null). */
function patchOf(row: AdminModelRow, draft: Draft): CapabilityPatch {
  const before = draftOf(row);
  const patch: CapabilityPatch = {};
  if (draft.relative_cost !== before.relative_cost) patch.relative_cost = Number(draft.relative_cost);
  if (draft.tier !== before.tier) patch.tier = draft.tier;
  if (draft.cost_level !== before.cost_level) patch.cost_level = draft.cost_level;
  for (const key of ["price_input_per_million", "price_output_per_million"] as const) {
    if (row.prices_editable && draft[key] !== before[key]) patch[key] = draft[key].trim() === "" ? null : Number(draft[key]);
  }
  return patch;
}

/**
 * Why: MAE-292: tune a model's routing order, tier, cost level and (openai-sdk
 * rows) prices without hand-editing YAML.
 * What: a card under the table for one row: the five fields (prices read-only
 * where the runtime reports its own cost), a warning when the file has
 * comments (kept when the edit can be made in place, else removed; the
 * original stays in `capabilities.yaml.bak`), Save → PATCH with the file's
 * etag as `If-Match`. A 409 `tracked_by_git` offers "Overwrite the committed
 * file" and resends with `confirm_tracked`; other refusals show inline.
 * Test: `ModelsTable.test.tsx` (edit flow, read-only prices, comments warning, tracked).
 */
export function CapabilityEditSheet({
  row,
  etag,
  hasComments,
  onClose,
}: {
  row: AdminModelRow;
  etag: string;
  hasComments: boolean;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => draftOf(row));
  const [confirmTracked, setConfirmTracked] = useState(false);
  const patch = usePatchCapability();
  const changes = patchOf(row, draft);
  const tracked = patch.error instanceof ApiError && patch.error.code === TRACKED_BY_GIT;
  const set = (key: keyof Draft) => (e: { target: { value: string } }) => {
    setDraft((d) => ({ ...d, [key]: e.target.value }));
  };

  const save = () => {
    const body = confirmTracked ? { ...changes, confirm_tracked: true } : changes;
    patch.mutate({ id: row.id, etag, patch: body });
  };

  return (
    <section className="card" aria-label={`Edit ${row.id}`} style={{ marginTop: 16 }}>
      <div className="card-title">
        <h2>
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
      {patch.isError && (
        <p className="err-line" role="alert" style={{ marginTop: 12 }}>
          {errorDetail(patch.error)}
        </p>
      )}
      {patch.isSuccess && (
        <p className="small" role="status" style={{ marginTop: 12 }}>
          Saved{patch.data.changed ? "" : " (no change)"}.{" "}
          {patch.data.comments_preserved ? "Comments kept." : "The file was rewritten without its comments; the original is in capabilities.yaml.bak."}
        </p>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <Button variant="primary" onClick={save} disabled={patch.isPending || Object.keys(changes).length === 0 || (tracked && !confirmTracked)}>
          {patch.isPending ? "Saving…" : "Save"}
        </Button>
        <Button variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
    </section>
  );
}
