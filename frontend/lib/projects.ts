/**
 * projects.ts - the words on the project screens (pure functions, unit-tested).
 * Why: the label under an answer is a promise ("your repo says why" vs "no reason found"), and the sentences about what is read, sent and
 * spent must be the same wherever they appear. Keeping them here lets the tests read them without a browser.
 */
import type { ProjectQuestion, ProjectView } from "./schemas";

export const WHY_CHAINS = ["decisions", "alternatives"];
export const NO_REASON_FILES = "No reason was found in the files I read.";
export const NO_REASON_WORDS = "You did not say why in your answers.";

/** The pill on a question, or null when the question is about general theory and there is no "why" to find. */
export function labelText(label: ProjectQuestion["label"], kind: ProjectView["kind"]): string | null {
  if (label === null) return null;
  if (label === "repo_says") return kind === "repo" ? "Your repo says why" : "You said why";
  if (label === "seen_in_code") return kind === "repo" ? "Seen in the code" : "In your description";
  return "No reason found";
}

/** For a "why" question with no stated reason: the sentence shown above the answer. */
export function missingReason(label: ProjectQuestion["label"], chain: string, kind: ProjectView["kind"]): string | null {
  if (!WHY_CHAINS.includes(chain) || label === "repo_says" || label === null) return null;
  return kind === "repo" ? NO_REASON_FILES : NO_REASON_WORDS;
}

/** Only links the server built to GitHub are made clickable. */
export const safeLink = (url: string | null): string | null => (url !== null && url.startsWith("https://github.com/") ? url : null);

export const isWorking = (p: Pick<ProjectView, "job">): boolean => p.job !== null && (p.job.status === "queued" || p.job.status === "running");

export const PROJECT_STEPS = [
  { id: "reading", label: "Reading the files" },
  { id: "finding", label: "Checking what is in them" },
  { id: "writing", label: "Writing questions" },
] as const;

export function projectStep(stage: string): number {
  return Math.max(0, PROJECT_STEPS.findIndex((s) => s.id === stage));
}

export const written = (p: Pick<ProjectView, "chains">): number => p.chains.filter((c) => c.questions.length > 0).length;

export const droppedLine = (n: number): string =>
  n === 1 ? "1 quote the model gave was not in the files, so it was thrown away." : `${n} quotes the model gave were not in the files, so they were thrown away.`;

/** An answer cut at its blanks ("[Your reason: ...]"), so the screen can mark what is still to be filled in. */
export function splitBlanks(answer: string): { text: string; blank: boolean }[] {
  return answer.split(/(\[Your (?:reason|number|answer):[^\]]*\])/).filter(Boolean).map((text) => ({ text, blank: /^\[Your (?:reason|number|answer):/.test(text) }));
}
export const BLANKS_HINT = "Fill in the marked blanks with what is true for you before you use this answer.";
export const KEPT_WORDS = "Kept in your own words.";
export const NOTHING_NEW = "Nothing new was found for this chain: there was no question that differs from the ones already asked.";

/** The chains the last finished job asked for and got nothing for, by their titles. */
export function nothingNewTitles(p: Pick<ProjectView, "job" | "chains">): string[] {
  if (p.job?.status !== "done") return [];
  return p.chains.filter((c) => p.job!.nothing_new.includes(c.id)).map((c) => c.title);
}

/** What "Generate more" costs, said before the button does anything. */
export function moreCost(p: Pick<ProjectView, "kind" | "more_calls" | "more_github_requests">): string {
  const calls = `${p.more_calls} model call${p.more_calls === 1 ? "" : "s"} with your key`;
  if (p.kind === "description") return `This makes ${calls}.`;
  return `This makes ${calls} and reads ${p.more_github_requests} file${p.more_github_requests === 1 ? "" : "s"} from GitHub again, as they were the first time.`;
}

/** Who receives the text: the company whose key is set in Settings (the key and the provider travel in the same request). */
const COMPANY: Record<string, string> = { anthropic: "Anthropic", openai: "OpenAI" };

/** What happens to the text, said beside the button that sends it. */
export function sentNotice(kind: ProjectView["kind"], provider: string): string[] {
  const what = kind === "repo"
    ? "We read up to 40 text files of the repository and keep none of them, only short quotes."
    : "Your answers are stored so the questions can quote them.";
  return [
    what,
    "Keys, passwords, emails and phone numbers that we recognise are removed first. A check like this can miss something.",
    provider === "gemini"
      ? "The text is sent to Google with your key. On a free key, Google may use and read it."
      : `The text is sent to ${COMPANY[provider] ?? "your AI provider"} with your key.`,
    kind === "repo" ? "About 8 model calls, and up to 43 of the 60 requests GitHub allows this server each hour." : "About 8 model calls.",
  ];
}

export const DESCRIPTION_FIELDS = [
  { key: "problem", label: "What problem did it solve?", required: true },
  { key: "my_part", label: "What was your part?", required: true },
  { key: "tools_and_why", label: "Which tools did you use, and why?", required: true },
  { key: "hardest_part", label: "What was the hardest part?", required: false },
  { key: "result", label: "What came of it?", required: false },
] as const;
