import { useState } from "react";
import { type AdminModelRow, useAdminModels, useClearQuota } from "../../api/adminModelsQueries";
import { errorDetail } from "../../api/client";
import { ConfigErrorBanner } from "../../components/ConfigErrorBanner";
import { Button } from "../../ds/Button";
import { CodeChip } from "../../ds/CodeChip";
import { type Column, DataTable } from "../../ds/DataTable";
import { MonoText } from "../../ds/MonoText";
import { StatusBadge } from "../../ds/StatusBadge";
import { CapabilityEditSheet } from "./CapabilityEditSheet";
import "./ModelsTable.css";

const price = (v: number | null | undefined) => (v == null ? "—" : `$${v}`);

/** What: the table's columns; `onEdit` opens the edit sheet for a row. */
function columns(onEdit: (id: string) => void): Column<AdminModelRow>[] {
  return [
    {
      key: "model",
      header: "Model",
      cell: (r) => (
        <div className="cell-wrap cell-wrap--model">
          <b>{r.name}</b> <CodeChip>{r.id}</CodeChip> <span className="muted small">{r.provider}</span>
          {!r.available && <span className="is-unavailable" hidden />}
          <div className="muted small">{r.runtimes.map((rt) => `${rt.runtime}: ${rt.identifier}`).join(", ")}</div>
        </div>
      ),
    },
    {
      key: "tier",
      header: "Tier / cost",
      cell: (r) => (
        <>
          {r.tier}
          <div className="muted small">{r.cost_level}</div>
        </>
      ),
    },
    {
      key: "order",
      header: "Routing order",
      numeric: true,
      cell: (r) => (
        <>
          <MonoText>{r.relative_cost}</MonoText>
          {r.overridden_fields.length > 0 && <span className="muted small"> (project)</span>}
        </>
      ),
    },
    {
      key: "prices",
      header: "Price in / out per M",
      numeric: true,
      cell: (r) =>
        r.prices_editable || r.price_input_per_million != null ? (
          <MonoText>
            {price(r.price_input_per_million)} / {price(r.price_output_per_million)}
          </MonoText>
        ) : (
          <span className="muted small">runtime-reported</span>
        ),
    },
    {
      key: "available",
      header: "Availability",
      cell: (r) =>
        r.available ? (
          <StatusBadge status="completed" label="available" />
        ) : (
          <div className="cell-wrap">
            <StatusBadge status="failed" label="unavailable" /> <span className="small muted">{r.unavailable_reason}</span>
          </div>
        ),
    },
    {
      key: "quota",
      header: "Quota",
      cell: (r) => (r.quota.exhausted ? <StatusBadge status="warn" label="exhausted" /> : <span className="muted">ok</span>),
    },
    {
      key: "speed",
      header: "Speed",
      numeric: true,
      cell: (r) =>
        r.tokens_per_second == null ? (
          <span className="muted small">not measured</span>
        ) : (
          <>
            <MonoText>{r.tokens_per_second.toFixed(1)} tok/s</MonoText>
            {r.latency_key && r.latency_key !== r.id && <span className="muted small"> as {r.latency_key}</span>}
          </>
        ),
    },
    {
      key: "key",
      header: "API key",
      cell: (r) =>
        r.api_key_env ? (
          <>
            <MonoText>{r.api_key_env.name}</MonoText>{" "}
            <StatusBadge status={r.api_key_env.set ? "completed" : "cancelled"} label={r.api_key_env.set ? "set" : "unset"} />
          </>
        ) : (
          <span className="muted small">—</span>
        ),
    },
    {
      key: "edit",
      header: "",
      cell: (r) => (
        <Button
          size="sm"
          aria-label={`Edit ${r.id}`}
          onClick={() => {
            onEdit(r.id);
          }}
        >
          Edit
        </Button>
      ),
    },
  ];
}

/**
 * Owner: S2 (MAE-291, MAE-292). Replaces the S0 stub below S1's DefaultModelCard.
 * Why: one table of every catalogue model with its availability, quota and
 * measured speed, so the operator sees why the router avoids a model, and a
 * safe way to tune routing order, tier, cost level and prices.
 * What: the `config_error` banner; "Clear quota" (this console only) with the
 * quota scope; the table (fetched once, no polling); latency keys no model
 * matches under "Other measurements"; the edit sheet for the chosen row.
 * Test: `ModelsTable.test.tsx`.
 */
export function ModelsTable() {
  const models = useAdminModels();
  const clear = useClearQuota();
  const [editing, setEditing] = useState<string | null>(null);

  if (models.isPending) return <p className="loading">Loading the model catalogue…</p>;
  if (models.isError) {
    return (
      <div className="notice notice--warn" role="alert">
        Could not load the model catalogue (GET /api/admin/models): {errorDetail(models.error)}
      </div>
    );
  }
  const data = models.data;
  const row = data.rows.find((r) => r.id === editing) ?? null;
  const exhausted = data.rows.filter((r) => r.quota.exhausted).length;

  return (
    <div style={{ marginTop: 16 }}>
      <ConfigErrorBanner error={data.config_error} />
      <div className="row" style={{ marginBottom: 12 }}>
        <Button
          size="sm"
          onClick={() => {
            clear.mutate();
          }}
          disabled={clear.isPending}
        >
          Clear quota
        </Button>
        <span className="muted small">
          Clears this console only. Quota is tracked by this console since {new Date(data.quota_since).toLocaleString()}; {exhausted}{" "}
          {exhausted === 1 ? "model is" : "models are"} marked exhausted.
        </span>
        {clear.isSuccess && (
          <span className="small" role="status">
            Cleared {clear.data.cleared.length}.
          </span>
        )}
        {clear.isError && (
          <span className="err-line" role="alert">
            {errorDetail(clear.error)}
          </span>
        )}
      </div>
      <div className="models-table">
        <DataTable caption="Model catalogue" columns={columns(setEditing)} rows={data.rows} rowKey={(r) => r.id} isCurrent={(r) => r.id === editing} />
      </div>
      <section aria-label="Other measurements" style={{ marginTop: 16 }}>
        <h3 className="small">Other measurements</h3>
        <p className="muted small">{data.latency_note}</p>
        {data.other_latency.length === 0 ? (
          <p className="muted small">None.</p>
        ) : (
          <ul className="small">
            {data.other_latency.map((m) => (
              <li key={m.key}>
                <CodeChip>{m.key}</CodeChip> {m.tokens_per_second == null ? "not measured" : `${m.tokens_per_second.toFixed(1)} tok/s`}
              </li>
            ))}
          </ul>
        )}
      </section>
      {row && (
        <CapabilityEditSheet
          key={row.id}
          row={row}
          etag={data.project_file.etag}
          hasComments={data.project_file.has_comments}
          tracked={data.project_file.tracked}
          onClose={() => {
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}
