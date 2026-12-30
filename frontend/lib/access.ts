import type { Me } from "./schemas";

// GitHub issues are public, so keep email addresses out of the prefilled request.
export const ACCESS_URL = `https://github.com/Sayan331/studygraph/issues/new?title=${encodeURIComponent("Access request")}&body=${encodeURIComponent(
  "I would like to build my own roadmaps on StudyGraph.\n\nSign in to the site once with this GitHub account, then send this.\nPlease do not write your email address here: issues are public.")}`;

export type Method = "github" | "email";

export function signInMethods(raw: string | undefined | null): Method[] {
  const wanted = (raw ?? "").split(",").map((w) => w.trim().toLowerCase());
  const found = (["github", "email"] as const).filter((m) => wanted.includes(m));
  return found.length > 0 ? found : ["github", "email"];
}

export const isNotInvited = (me: Me | undefined): boolean => me !== undefined && !me.invited;

export const isInviteOnlyRefusal = (status: number, message: string): boolean => status === 403 && /invite-only/i.test(message);

export const isLimitRefusal = (status: number): boolean => status === 429;
