export const MODULE_HUES = [175, 25, 335, 145, 45, 205, 300];

export const hue = (moduleIndex: number): number => MODULE_HUES[moduleIndex % MODULE_HUES.length] ?? 212;
export const moduleColor = (moduleIndex: number, lightness = 60, saturation = 80): string => `hsl(${hue(moduleIndex)} ${Math.round(saturation * 0.55)}% ${lightness}%)`;

export const CHAIN = { stroke: "#9b85ff", glow: "#6b4ceb", marker: "#b3a3ff" } as const;
export const GRAPH_BG = "#121116";
export const DONE_BADGE = "#6b4ceb";
export const NODE_EMPTY = "#1c1825";
