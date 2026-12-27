/**
 * format.ts - small display helpers: timestamps and YouTube links.
 * Why: the same "1:15" and "watch at this second" rules are used in the node panel and the Path view.
 */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

/** A link that opens YouTube at the exact second the segment starts. */
export const youtubeUrl = (id: string, startSeconds: number): string => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}&t=${Math.floor(startSeconds)}s`;

/** Only http(s) links are ever rendered as links (a stored URL could be anything). */
export const safeHref = (url: string): string | null => /^https?:\/\//i.test(url) ? url : null;

/** An hour figure as a whole number with separators: "812 h", "1,113 h". */
export const hoursFigure = (hours: number): string => `${Math.round(hours).toLocaleString("en-US")} h`;

/** A total: "25 min" under an hour, then the nearest whole hour. */
export const totalText = (minutes: number): string => (minutes < 60 ? `${minutes} min` : hoursFigure(minutes / 60));

/** One practice item or project: whole hours when it is exactly that, else minutes, so 90 minutes is never rounded up to "2 h". */
export const durationText = (minutes: number): string => (minutes % 60 === 0 && minutes > 0 ? hoursFigure(minutes / 60) : `${minutes} min`);
