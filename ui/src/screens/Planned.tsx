import { CodeChip } from "../ds/CodeChip";
import { PageHeader } from "../ds/PageHeader";

export interface PlannedProps {
  title: string;
  slice: "A" | "B" | "C";
  what: string;
  stories: string[];
}

/**
 * Why: routes for later slices exist now so navigation and deep links are
 * stable; they must say plainly what arrives and when.
 * What: the preview's dashed `.planned` panel with a slice tag and stories.
 * Test: App test navigates to /launch and finds "Planned in Slice B".
 */
export function Planned({ title, slice, what, stories }: PlannedProps) {
  return (
    <>
      <PageHeader title={title} />
      <div className="planned">
        <div className="row">
          <span className="tag-phase">Slice {slice}</span>
          <h2>Planned in Slice {slice}</h2>
        </div>
        <p className="ink-2" style={{ marginTop: 8 }}>
          {what}
        </p>
        <p className="small muted" style={{ marginTop: 8 }}>
          Stories:{" "}
          {stories.map((s, i) => (
            <span key={s}>
              {i > 0 && " "}
              <CodeChip>{s}</CodeChip>
            </span>
          ))}{" "}
          in <CodeChip>docs/maestro-user-stories.csv</CodeChip>
        </p>
      </div>
    </>
  );
}
