import { Link } from "react-router";
import { ApiError } from "../api/client";
import { fmtWhen, shortId } from "../lib/format";
import { holderOf } from "../lib/runs";

/**
 * Why/What: the LaunchConfirm `.err-line`: "Lock held by <run> · ui · pid
 * 4242 · since Today 13:02 (run_in_progress)", the run id linking to its
 * detail page; any other error shows its message.
 * Test: Launch.test 409 case reads the holder text.
 */
export function RunConflict({ error }: { error: unknown }) {
  if (!error) return null;
  const h = holderOf(error);
  if (!h) {
    const msg = error instanceof ApiError ? (error.code ?? error.message) : error instanceof Error ? error.message : "Request failed";
    return (
      <span className="err-line" role="alert">
        Could not start the run: {msg}
      </span>
    );
  }
  const tail = [h.surface, h.pid != null ? `pid ${h.pid}` : null, h.started ? `since ${fmtWhen(h.started)}` : null].filter(Boolean).join(" · ");
  return (
    <span className="err-line" role="alert">
      Lock held by{" "}
      {h.runId ? (
        <Link className="mono-text" to={`/runs/${h.runId}`}>
          {shortId(h.runId)}
        </Link>
      ) : (
        "another run"
      )}
      {tail ? ` · ${tail}` : ""} ({h.code})
    </span>
  );
}
