/**
 * theme.ts - one hue per module (the graph, lanes, path headers and chips all use it). Softened so the hues
 * sit inside the dark #121116 / purple #6B4CEB palette: saturation is scaled down and no hue repeats the purple of the selected chain.
 * Why: colour tells modules apart, but never carries meaning alone (status uses the filled / half / dashed / hollow shapes).
 */
export const MODULE_HUES = [175, 25, 335, 145, 45, 205, 300];

export const hue = (moduleIndex: number): number => MODULE_HUES[moduleIndex % MODULE_HUES.length] ?? 212;
/** `saturation` is the old vivid scale (0-100); it is multiplied by 0.55 so every caller gets the softened version. */
export const moduleColor = (moduleIndex: number, lightness = 60, saturation = 80): string => `hsl(${hue(moduleIndex)} ${Math.round(saturation * 0.55)}% ${lightness}%)`;

/** The selected prerequisite chain: the app's one accent, purple. */
export const CHAIN = { stroke: "#9b85ff", glow: "#6b4ceb", marker: "#b3a3ff" } as const;
export const GRAPH_BG = "#121116";
/** The check badge on a concept the learner marked done (the one accent colour). */
export const DONE_BADGE = "#6b4ceb";
export const NODE_EMPTY = "#1c1825";
