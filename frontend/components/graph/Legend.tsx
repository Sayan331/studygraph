/**
 * Legend.tsx - what the circle shapes mean (shown on the graph; the same shapes work without colour).
 */
import { Check } from "lucide-react";
import { DONE_BADGE, moduleColor, NODE_EMPTY } from "@/lib/theme";

const swatch = "inline-block size-4 rounded-full align-[-3px] mr-1.5 border-2";

export function Legend({ curated = false, hue = 0 }: { curated?: boolean; hue?: number }) {
  const fill = moduleColor(hue, 62), ring = moduleColor(hue, 74);
  return (
    <ul aria-label="Legend" className="absolute bottom-3 left-3 z-10 flex max-w-[calc(100%-250px)] flex-wrap gap-x-4 gap-y-1 rounded-2xl border-[0.8px] border-line bg-panel/95 px-4 py-2.5 text-xs text-muted">
      <li><span className={swatch} style={{ background: fill, borderColor: ring }} />Video segments</li>
      <li><span className={swatch} style={{ background: `linear-gradient(90deg,${fill} 50%,${NODE_EMPTY} 50%)`, borderColor: ring }} />Articles only</li>
      <li><span className={swatch} style={{ background: NODE_EMPTY, borderColor: ring, borderStyle: "dashed" }} />{curated ? "Note only (written for this roadmap)" : "Note only (written by StudyGraph)"}</li>
      <li><span className={`${swatch} border`} style={{ borderColor: ring }} />{curated ? "Nothing chosen" : "Not prepared yet"}</li>
      <li><span aria-hidden className="mr-1.5 inline-grid size-4 place-items-center rounded-full align-[-3px] text-white" style={{ background: DONE_BADGE }}><Check size={11} strokeWidth={3} /></span>Done</li>
      <li>Bigger circle = more advanced</li>
    </ul>
  );
}
