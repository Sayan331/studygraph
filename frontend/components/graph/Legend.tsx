/**
 * Legend.tsx - what the circle shapes mean (shown on the graph; the same shapes work without colour).
 */
const swatch = "inline-block size-4 rounded-full align-[-3px] mr-1.5 border-2";

export function Legend() {
  return (
    <ul aria-label="Legend" className="absolute bottom-3 left-3 z-10 flex gap-4 rounded-xl border border-line bg-panel/90 px-3.5 py-2 text-xs">
      <li><span className={swatch} style={{ background: "hsl(212 80% 62%)", borderColor: "hsl(212 80% 74%)" }} />Video segments</li>
      <li><span className={swatch} style={{ background: "linear-gradient(90deg,hsl(212 80% 62%) 50%,#111936 50%)", borderColor: "hsl(212 80% 74%)" }} />Articles only</li>
      <li><span className={swatch} style={{ background: "#111936", borderColor: "hsl(212 80% 74%)", borderStyle: "dashed" }} />Note only (written by StudyGraph)</li>
      <li><span className={`${swatch} border`} style={{ borderColor: "hsl(212 80% 74%)" }} />Not prepared yet</li>
      <li className="text-muted">Size = estimated minutes</li>
    </ul>
  );
}
