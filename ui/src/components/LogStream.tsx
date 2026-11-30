import { memo, useLayoutEffect, useRef, useState } from "react";
import { fmtTs } from "../lib/format";
import type { LogLine } from "../lib/events";
import { isNearBottom } from "../lib/scroll";
import { prefersReducedMotion } from "../lib/useNow";

/**
 * Why: a streaming log re-renders on every frame; unchanged lines (stable
 * LogLine objects from the store) must not.
 * What: one line plus its critic findings, memoised on the line and its fade flag.
 * Test: covered by the LogStream render tests.
 */
const LogRow = memo(function LogRow({ line, isNew }: { line: LogLine; isNew: boolean }) {
  const cls = ["log-line", line.kind ? `log-line--${line.kind}` : "", isNew ? "is-new" : ""].filter(Boolean).join(" ");
  return (
    <div className="log-group">
      <div className={cls}>
        <span className="ts">{fmtTs(line.ts)}</span>
        <span className="ty">{line.name}</span>
        <span className="msg">{line.msg}</span>
      </div>
      {line.findings.map((f, j) => (
        <div key={j} className="log-line log-line--warn log-line--sub">
          <span className="ts" />
          <span className="ty">{"  finding"}</span>
          <span className="msg">{[f.loc, f.text].filter(Boolean).join(" · ")}</span>
        </div>
      ))}
    </div>
  );
});

export interface LogStreamProps {
  lines: LogLine[];
  label: string;
  /** Shown when there are no lines yet. */
  emptyText?: string;
  /** Dashboard card variant: auto height capped at 140 px, not focusable. */
  compact?: boolean;
}

/**
 * Why: MAE-125: the run log streams live; screen readers hear new lines
 * politely, keyboard users can scroll it, and motion respects the OS setting.
 * What: the preview's `.log-stream` with `ts`/`type`/`msg` columns, kind
 * modifiers (tool, text, warn, done, crit), critic findings as indented
 * `finding` sub-lines, autoscroll only when already at the bottom, and the
 * `is-new` fade for lines appended after mount unless reduced motion is on.
 * Test: `LogStream.test.tsx`.
 */
export function LogStream({ lines, label, emptyText = "waiting for first event…", compact = false }: LogStreamProps) {
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [firstNew] = useState(() => lines.length);
  const animate = !compact && !prefersReducedMotion();

  useLayoutEffect(() => {
    const el = ref.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines]);

  const onScroll = () => {
    const el = ref.current;
    if (el) stick.current = isNearBottom(el);
  };

  return (
    <div
      ref={ref}
      className="log-stream"
      style={compact ? { height: "auto", maxHeight: 140 } : undefined}
      role="log"
      aria-live="polite"
      aria-label={label}
      tabIndex={compact ? undefined : 0}
      onScroll={onScroll}
    >
      {lines.length === 0 ? (
        <div className="log-empty">{emptyText}</div>
      ) : (
        lines.map((line, i) => <LogRow key={line.id} line={line} isNew={animate && i >= firstNew} />)
      )}
    </div>
  );
}
