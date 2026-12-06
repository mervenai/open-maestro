import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { errorDetail } from "../../api/client";

/**
 * Owner: S3 (MAE-293). Why: the Agents, Sources & skills and MCP tabs each
 * read one or two admin GETs and must say "loading" or why a read failed the
 * same way. What: the loading line, the error line (`role="alert"`), or
 * `children(data)` once the query has data.
 * Test: Agents.test (error), SourcesSkills.test and Mcp.test (data).
 */
export function RegistryQuery<T>({ query, what, children }: { query: UseQueryResult<T>; what: string; children: (data: T) => ReactNode }) {
  if (query.isPending) {
    return (
      <p className="muted" role="status">
        Loading {what}…
      </p>
    );
  }
  if (query.isError) {
    return (
      <p className="err-line" role="alert">
        Could not load {what}: {errorDetail(query.error)}
      </p>
    );
  }
  return <>{children(query.data)}</>;
}
