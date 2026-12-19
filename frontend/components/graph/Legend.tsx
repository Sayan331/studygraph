/**
 * Legend.tsx - what the circle shapes mean (shown on the graph; the same shapes work without colour).
 */
import { moduleColor, NODE_EMPTY } from "@/lib/theme";

const swatch = "inline-block size-4 rounded-full align-[-3px] mr-1.5 border-2";

export function Legend() {
  const fill = moduleColor(0, 62), ring = moduleColor(0, 74);
  return (
    <ul aria-label="Legend" className="absolute bottom-3 left-3 z-10 flex gap-4 rounded-2xl border-[0.8px] border-line bg-panel/95 px-4 py-2.5 text-xs text-muted">
      <li><span className={swatch} style={{ background: fill, borderColor: ring }} />Video segments</li>
      <li><span className={swatch} style={{ background: `linear-gradient(90deg,${fill} 50%,${NODE_EMPTY} 50%)`, borderColor: ring }} />Articles only</li>
      <li><span className={swatch} style={{ background: NODE_EMPTY, borderColor: ring, borderStyle: "dashed" }} />Note only (written by StudyGraph)</li>
      <li><span className={`${swatch} border`} style={{ borderColor: ring }} />Not prepared yet</li>
      <li>Size = estimated minutes</li>
    </ul>
  );
}
