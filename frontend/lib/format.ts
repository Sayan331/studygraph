export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

export const youtubeUrl = (id: string, startSeconds: number): string => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}&t=${Math.floor(startSeconds)}s`;

/** Only link to http(s); stored URLs may use other schemes. */
export const safeHref = (url: string): string | null => /^https?:\/\//i.test(url) ? url : null;

export const hoursFigure = (hours: number): string => `${Math.round(hours).toLocaleString("en-US")} h`;

export const totalText = (minutes: number): string => (minutes < 60 ? `${minutes} min` : hoursFigure(minutes / 60));

export const durationText = (minutes: number): string => (minutes % 60 === 0 && minutes > 0 ? hoursFigure(minutes / 60) : `${minutes} min`);
