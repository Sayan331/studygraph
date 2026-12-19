/**
 * intake.ts - turning the intake form's text boxes into the `Intake` the backend expects, and validating them.
 * Why: pure functions (no React) so the rules are unit-tested: topics and lists are comma-separated, hours and days are numbers,
 * limits match the backend's (topics 1-5, known topics 30, channels 10, background 1000 characters).
 */
import type { Goal, Intake } from "./schemas";

export type IntakeForm = {
  topics: string; goal: Goal; targetRole: string; background: string; weeklyHours: string; deadlineDays: string; channels: string; known: string;
};

export const EMPTY_FORM: IntakeForm = { topics: "", goal: "placement", targetRole: "", background: "", weeklyHours: "10", deadlineDays: "", channels: "", known: "" };

export const splitList = (text: string): string[] => text.split(/[,\n]/).map((t) => t.trim()).filter(Boolean);

export type FormErrors = Partial<Record<keyof IntakeForm, string>>;

export function validate(form: IntakeForm): FormErrors {
  const errors: FormErrors = {};
  const topics = splitList(form.topics);
  if (topics.length === 0) errors.topics = "Enter at least one topic, for example: RAG";
  else if (topics.length > 5) errors.topics = "Up to 5 topics, separated by commas.";
  if (form.background.length > 1000) errors.background = "Keep this under 1000 characters.";
  const hours = Number(form.weeklyHours);
  if (!Number.isInteger(hours) || hours < 1 || hours > 80) errors.weeklyHours = "A whole number from 1 to 80.";
  if (form.deadlineDays.trim() !== "") {
    const days = Number(form.deadlineDays);
    if (!Number.isInteger(days) || days < 1 || days > 1000) errors.deadlineDays = "A whole number of days from 1 to 1000, or leave empty.";
  }
  if (splitList(form.channels).length > 10) errors.channels = "Up to 10 channels.";
  if (splitList(form.known).length > 30) errors.known = "Up to 30 topics.";
  return errors;
}

export function toIntake(form: IntakeForm, answers: Intake["answers"] = []): Intake {
  return {
    topics: splitList(form.topics), goal: form.goal, target_role: form.targetRole.trim(), background: form.background.trim(),
    weekly_hours: Number(form.weeklyHours), deadline_days: form.deadlineDays.trim() === "" ? null : Number(form.deadlineDays),
    preferred_channels: splitList(form.channels), known_topics: splitList(form.known),
    answers: answers.filter((a) => a.answer.trim() !== "").map((a) => ({ question: a.question, answer: a.answer.trim() })),
  };
}
