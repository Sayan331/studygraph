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

export function createdLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}
