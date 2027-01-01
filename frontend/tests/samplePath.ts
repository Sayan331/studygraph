import path from "../lib/sample/path.json";

const id = "example";
const segment = { youtube_id: id, start_s: 15, end_s: 75, role: "primary", ref: "example:15-75", summary: "A tokenization example." };
const video = { youtube_id: id, title: "Tokenization example", channel_title: "Example channel", duration_s: 300 };

export const publicPath = {
  ...path,
  steps: path.steps.map((step) => step.concept_slug.endsWith(".text-preprocessing")
    ? { ...step, segments: [segment], videos: { [id]: video }, watch_minutes: 1, time_label: "4 min" }
    : step),
};
