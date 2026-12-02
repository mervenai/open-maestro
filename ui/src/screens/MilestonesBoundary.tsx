import type { ReactNode } from "react";
import { ApiError, ERROR_CODES, errorDetail } from "../api/client";
import { useMilestones } from "../api/queries";
import type { MilestonePlan } from "../api/types";
import { Button } from "../ds/Button";
import { NotInitialized } from "./NotInitialized";

/**
 * Why: Dashboard and Milestones both depend on `/api/milestones` and must
 * handle the same three non-data states identically.
 * What: loading → status line; 404 not_initialized → NotInitialized screen;
 * other errors → a warning notice with Retry (401 is handled globally);
 * success → `children(plan)`.
 * Test: Dashboard tests cover data and not_initialized; Milestones test
 * covers data.
 */
export function MilestonesBoundary({ children }: { children: (plan: MilestonePlan) => ReactNode }) {
  const q = useMilestones();
  if (q.isPending) {
    return (
      <p className="loading" role="status">
        Loading milestones…
      </p>
    );
  }
  if (q.isError) {
    const err = q.error;
    if (err instanceof ApiError && err.code === ERROR_CODES.NOT_INITIALIZED) {
      return <NotInitialized path={err.body?.path ?? null} />;
    }
    if (err instanceof ApiError && err.status === 401) return null;
    return (
      <div className="notice notice--warn" role="alert">
        <p>
          Could not load the milestone plan ({err.message}): {errorDetail(err)}
        </p>
        <div className="row" style={{ marginTop: 8 }}>
          <Button size="sm" onClick={() => void q.refetch()}>
            Retry
          </Button>
        </div>
      </div>
    );
  }
  return <>{children(q.data)}</>;
}
