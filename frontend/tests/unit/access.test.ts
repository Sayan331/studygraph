/**
 * access.test.ts - the small "who may do what" rules (lib/access.ts): which sign-in buttons show, when the invite-only card replaces the form, and how a
 * refusal from the server is recognised. The card must appear ONLY when the server positively says "not invited" (never while /me is loading or has failed).
 */
import { describe, expect, it } from "vitest";
import { isInviteOnlyRefusal, isLimitRefusal, isNotInvited, signInMethods } from "@/lib/access";
import { me } from "@/lib/schemas";

describe("signInMethods", () => {
  it("offers both by default", () => {
    for (const v of [undefined, null, "", "  ", "github,email", "email,github", " GitHub , Email "]) expect(signInMethods(v), String(v)).toEqual(["github", "email"]);
  });
  it("offers only GitHub when the site says so", () => {
    expect(signInMethods("github")).toEqual(["github"]);
    expect(signInMethods(" GITHUB ")).toEqual(["github"]);
  });
  it("offers only email when asked", () => expect(signInMethods("email")).toEqual(["email"]));
  it("ignores unknown words and never ends up with no button", () => {
    expect(signInMethods("github,twitter")).toEqual(["github"]);
    expect(signInMethods("twitter")).toEqual(["github", "email"]);
  });
});

describe("isNotInvited", () => {
  it("is true only when the server said invited=false", () => {
    expect(isNotInvited({ email: "a@b.c", email_verified: true, invited: false })).toBe(true);
    expect(isNotInvited({ email: "a@b.c", email_verified: true, invited: true })).toBe(false);
  });
  it("is false while /me is loading or failed (the form shows; the server still refuses)", () => expect(isNotInvited(undefined)).toBe(false));
});

describe("refusals", () => {
  it("recognises the invite-only 403 by status and sentence", () => {
    expect(isInviteOnlyRefusal(403, "StudyGraph is invite-only for now. You can still look at the sample roadmap.")).toBe(true);
    expect(isInviteOnlyRefusal(403, "This is the public sample; it cannot be changed.")).toBe(false);
    expect(isInviteOnlyRefusal(404, "invite-only")).toBe(false);
  });
  it("recognises a limit answer", () => {
    expect(isLimitRefusal(429)).toBe(true);
    expect(isLimitRefusal(403)).toBe(false);
  });
});

describe("the /me reply shape", () => {
  it("accepts what the backend sends, with or without an email", () => {
    expect(me.parse({ email: "a@b.c", email_verified: true, invited: true }).invited).toBe(true);
    expect(me.parse({ email: null, email_verified: false, invited: false }).email).toBeNull();
  });
  it("rejects a reply that lacks the invited flag", () => expect(() => me.parse({ email: "a@b.c", email_verified: true })).toThrow());
});
