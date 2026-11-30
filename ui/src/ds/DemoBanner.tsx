/**
 * Why: demo mode must be unmistakable (scripted runtime, no tokens spent).
 * What: the preview's top banner; renders nothing unless `demo` is true.
 * Test: demo=false → no role=note; demo=true → "DEMO" inside role=note.
 */
export function DemoBanner({ demo }: { demo: boolean }) {
  if (!demo) return null;
  return (
    <div className="demo-banner" role="note">
      <strong>DEMO</strong>
      <span>Scripted runtime · no tokens used · fixture project</span>
      <span className="spacer" />
      <span className="mono-text" style={{ opacity: 0.8 }}>
        maestro --ui --demo
      </span>
    </div>
  );
}
