import { useState, type SubmitEvent } from "react";
import { useAddBlocker, useResolveBlocker } from "../../api/queries";
import type { Blocker, Epic, Milestone } from "../../api/types";
import { Button } from "../../ds/Button";
import { showToast } from "../../ds/toastStore";
import { fmtStamp } from "../../lib/format";
import { useBoardError } from "./useBoardError";

interface Props {
  epic: Epic;
  milestone: Milestone;
  etag?: string;
}

const ISO_ID = /^\d{4}-\d{2}-\d{2}T/;

/**
 * Why: hand-written ids ("RR-2") are meaningful; ids minted by the server are
 * ISO timestamps that only repeat the "raised" date.
 * What: "Blocker RR-2", or just "Blocker" for a timestamp id.
 * Test: Milestones.test finds "Blocker RR-2".
 */
function blockerTitle(b: Blocker): string {
  return ISO_ID.test(b.id) ? "Blocker" : `Blocker ${b.id}`;
}

/**
 * Why: DN-14 / MAE-135, raise and clear blockers where the work is shown.
 * What: one `.blocker` card per open blocker with **Resolve** (DELETE), then
 * an "Add blocker" toggle revealing an inline form (description, owner).
 * Test: Milestones.test add/resolve cases assert the requests.
 */
export function Blockers({ epic, milestone, etag }: Props) {
  const resolve = useResolveBlocker();
  const onError = useBoardError();
  const open = milestone.blockers.filter((b) => !b.resolved_at);

  function onResolve(b: Blocker) {
    resolve.mutate(
      { epicId: epic.id, milestoneId: milestone.id, blockerId: b.id, etag },
      {
        onSuccess: () => {
          showToast("Blocker resolved · written to milestones.yaml");
        },
        onError,
      },
    );
  }

  return (
    <>
      {open.map((b) => (
        <div key={b.id} className="blocker" data-testid="blocker">
          <b>{blockerTitle(b)}</b>
          <br />
          {b.description}
          <div className="row small muted" style={{ marginTop: 4 }}>
            raised {fmtStamp(b.created_at, true)}
            <span className="spacer" />
            <Button
              size="sm"
              disabled={resolve.isPending}
              aria-label={`Resolve blocker: ${b.description}`}
              onClick={() => {
                onResolve(b);
              }}
            >
              Resolve
            </Button>
          </div>
        </div>
      ))}
      <AddBlocker epic={epic} milestone={milestone} etag={etag} />
    </>
  );
}

function AddBlocker({ epic, milestone, etag }: Props) {
  const add = useAddBlocker();
  const onError = useBoardError();
  const [formOpen, setFormOpen] = useState(false);
  const [description, setDescription] = useState("");
  const [owner, setOwner] = useState("");

  if (!formOpen) {
    return (
      <div>
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Add blocker to ${milestone.name}`}
          onClick={() => {
            setFormOpen(true);
          }}
        >
          + Add blocker
        </Button>
      </div>
    );
  }

  function submit(e: SubmitEvent<HTMLFormElement>) {
    e.preventDefault();
    const text = description.trim();
    if (!text) return;
    const who = owner.trim();
    add.mutate(
      { epicId: epic.id, milestoneId: milestone.id, body: { description: text, etag, ...(who ? { owner: who } : {}) } },
      {
        onSuccess: () => {
          showToast("Blocker added · written to milestones.yaml");
          setDescription("");
          setOwner("");
          setFormOpen(false);
        },
        onError,
      },
    );
  }

  return (
    <form className="ms-form" aria-label={`New blocker for ${milestone.name}`} onSubmit={submit}>
      <label>
        Description
        <input
          value={description}
          required
          autoFocus
          onChange={(e) => {
            setDescription(e.target.value);
          }}
        />
      </label>
      <label>
        Owner (optional)
        <input
          value={owner}
          onChange={(e) => {
            setOwner(e.target.value);
          }}
        />
      </label>
      <div className="ms-actions">
        <Button type="submit" size="sm" variant="primary" disabled={add.isPending || !description.trim()}>
          Add blocker
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            setFormOpen(false);
          }}
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}
