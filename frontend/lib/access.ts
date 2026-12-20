/**
 * access.ts - small pure rules about who may do what, so components stay free of string checks (unit tests: tests/unit/access.test.ts).
 * Why: the backend launches invite-only: `GET /me` says whether the signed-in learner is on the list, and a refused action answers 403 (not invited)
 * or 429 (a limit is used up). These helpers decide which message and which screen the learner sees.
 */
import type { Me } from "./schemas";

export type Method = "github" | "email";

/** "github" -> ["github"]; "github,email" or nothing -> both; unknown words are ignored; an empty result falls back to both (a sign-in page with no button is useless). */
export function signInMethods(raw: string | undefined | null): Method[] {
  const wanted = (raw ?? "").split(",").map((w) => w.trim().toLowerCase());
  const found = (["github", "email"] as const).filter((m) => wanted.includes(m));
  return found.length > 0 ? found : ["github", "email"];
}

/** True only when the server positively said "not invited". While /me is loading or failed we show the normal form: the server refuses anyway. */
export const isNotInvited = (me: Me | undefined): boolean => me !== undefined && !me.invited;

/** A 403 from a work route because the learner is not on the invite list (the server's sentence says "invite-only"). */
export const isInviteOnlyRefusal = (status: number, message: string): boolean => status === 403 && /invite-only/i.test(message);

/** A limit answer (429): the server's own sentence already says which limit and when it resets, so it is shown as it is. */
export const isLimitRefusal = (status: number): boolean => status === 429;
