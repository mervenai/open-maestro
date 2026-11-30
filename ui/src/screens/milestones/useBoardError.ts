import { useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { queryKeys } from "../../api/queries";
import { showToast } from "../../ds/toastStore";
import { describeMutationError, MUTATION_ERRORS, type MutationProblem } from "../../lib/milestones";

/**
 * Why: every board action fails the same ways; a drift means the board is
 * stale, so it must reload rather than let the operator retry blind.
 * What: returns a handler that toasts the reason, reloads the plan on
 * `drift`, and hands back the described problem for inline rendering.
 * Test: Milestones.test 409 cases assert the toast/inline text.
 */
export function useBoardError(): (err: unknown) => MutationProblem {
  const qc = useQueryClient();
  return (err) => {
    const problem = describeMutationError(err);
    if (err instanceof ApiError && err.code === MUTATION_ERRORS.DRIFT) {
      void qc.invalidateQueries({ queryKey: queryKeys.milestones });
    }
    if (err instanceof ApiError && err.status === 401) return problem; // global session screen
    showToast(problem.message);
    return problem;
  };
}
