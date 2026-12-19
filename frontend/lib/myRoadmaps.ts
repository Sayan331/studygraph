/**
 * myRoadmaps.ts - the words and dates on the "My roadmaps" cards (pure functions, unit-tested).
 * Why: the server's status values ("resolving", "failed") are internal; the learner sees plain words, and an unknown future status degrades to
 * "Unknown" instead of leaking a raw value.
 */
export type Tone = "ok" | "bad" | "neutral";

const STATUS: Record<string, { label: string; tone: Tone }> = {
  ready: { label: "Ready", tone: "ok" },
  planning: { label: "Planning…", tone: "neutral" },
  resolving: { label: "Finding videos…", tone: "neutral" },
  draft: { label: "Draft", tone: "neutral" },
  failed: { label: "Needs attention", tone: "bad" },
};

export const statusInfo = (status: string): { label: string; tone: Tone } => STATUS[status] ?? { label: "Unknown", tone: "neutral" };

export function modulesLine(prepared: number, total: number): string {
  if (total === 0) return "No modules yet";
  return `${prepared} of ${total} module${total === 1 ? "" : "s"} prepared`;
}

/** "19 Dec 2026" in the viewer's own time zone; "" for a date that cannot be read. */
export function createdLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}
