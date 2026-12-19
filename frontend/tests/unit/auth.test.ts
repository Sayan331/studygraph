/**
 * auth.test.ts - the pure sign-in logic (lib/auth.ts): where we may send the learner after sign-in, the remembered "next" page, and how a
 * Supabase user becomes a name and avatar for the header. These guard against OPEN REDIRECTS: a link like /sign-in?next=//evil.com must never
 * carry a learner to another site.
 */
import { describe, expect, it } from "vitest";
import { avatarUrl, displayName, DEFAULT_NEXT, initials, rememberNext, safeNext, signInPath, takeNext } from "@/lib/auth";

describe("safeNext", () => {
  it("keeps ordinary in-app paths, with their query and hash", () => {
    for (const ok of ["/new", "/roadmaps", "/r/b03300fa-df93-4e8b-ae31-86a673012a23", "/r/abc?tab=path", "/settings#keys"]) expect(safeNext(ok)).toBe(ok);
  });

  it("falls back to My roadmaps when there is nothing usable", () => {
    for (const v of [null, undefined, "", "   "]) expect(safeNext(v)).toBe(DEFAULT_NEXT);
  });

  it("refuses everything that could leave the site", () => {
    const attacks = [
      "//evil.com", "//evil.com/path", "/\\evil.com", "\\\\evil.com", "\\evil.com", "https://evil.com", "http://evil.com", "HTTPS://evil.com",
      "javascript:alert(1)", "data:text/html,hi", "evil.com", "new", "/\t/evil.com", "/\n/evil.com", "/\r/evil.com", "/ /evil.com", " //evil.com",
      "/%5Cevil.com/../..//x" , "///evil.com", "/\u0000evil",
    ];
    for (const a of attacks) expect(safeNext(a), JSON.stringify(a)).toBe(DEFAULT_NEXT);
  });

  it("does not bounce back to the sign-in pages themselves (a loop)", () => {
    for (const v of ["/sign-in", "/sign-in?next=/new", "/auth/callback", "/auth/callback?code=x"]) expect(safeNext(v)).toBe(DEFAULT_NEXT);
  });

  it("refuses absurdly long values", () => {
    expect(safeNext("/" + "a".repeat(3000))).toBe(DEFAULT_NEXT);
  });
});

describe("signInPath", () => {
  it("builds /sign-in with the page to come back to, encoded", () => {
    expect(signInPath("/new")).toBe("/sign-in?next=%2Fnew");
    expect(signInPath("/r/abc?tab=path")).toBe("/sign-in?next=%2Fr%2Fabc%3Ftab%3Dpath");
  });
  it("never puts an unsafe page in the link", () => {
    expect(signInPath("//evil.com")).toBe(`/sign-in?next=${encodeURIComponent(DEFAULT_NEXT)}`);
  });
});

function fakeStorage() {
  const data = new Map<string, string>();
  return { data, getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), removeItem: (k: string) => void data.delete(k) };
}

describe("rememberNext / takeNext", () => {
  it("hands back the remembered page once, then forgets it", () => {
    const s = fakeStorage();
    rememberNext(s, "/new", 1_000);
    expect(takeNext(s, 2_000)).toBe("/new");
    expect(takeNext(s, 2_000)).toBe(DEFAULT_NEXT);
    expect(s.data.size).toBe(0);
  });

  it("forgets it after 10 minutes (a stale sign-in attempt must not steer a later one)", () => {
    const s = fakeStorage();
    rememberNext(s, "/new", 0);
    expect(takeNext(s, 10 * 60_000 + 1)).toBe(DEFAULT_NEXT);
  });

  it("never stores or returns an unsafe page", () => {
    const s = fakeStorage();
    rememberNext(s, "//evil.com", 0);
    expect(takeNext(s, 1)).toBe(DEFAULT_NEXT);
    s.setItem("studygraph.next", JSON.stringify({ path: "//evil.com", at: 0 }));       // even if something else wrote it
    expect(takeNext(s, 1)).toBe(DEFAULT_NEXT);
  });

  it("survives garbage in storage and a storage that throws", () => {
    const s = fakeStorage();
    s.setItem("studygraph.next", "not json");
    expect(takeNext(s, 1)).toBe(DEFAULT_NEXT);
    const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); }, removeItem: () => { throw new Error("blocked"); } };
    expect(() => rememberNext(broken, "/new", 0)).not.toThrow();
    expect(takeNext(broken, 0)).toBe(DEFAULT_NEXT);
  });
});

describe("displayName / initials / avatarUrl", () => {
  it("prefers the full name, then other names, then the start of the email", () => {
    expect(displayName({ email: "a@b.co", user_metadata: { full_name: "Ada Lovelace", name: "ada" } })).toBe("Ada Lovelace");
    expect(displayName({ email: "a@b.co", user_metadata: { name: "ada" } })).toBe("ada");
    expect(displayName({ email: "a@b.co", user_metadata: { user_name: "ada-gh" } })).toBe("ada-gh");
    expect(displayName({ email: "grace.hopper@navy.mil", user_metadata: {} })).toBe("grace.hopper");
    expect(displayName({ email: undefined, user_metadata: undefined })).toBe("Signed in");
  });

  it("makes one or two capital letters for the avatar circle", () => {
    expect(initials("Ada Lovelace")).toBe("AL");
    expect(initials("ada")).toBe("A");
    expect(initials("grace.hopper")).toBe("G");
    expect(initials("  ")).toBe("?");
    expect(initials("Mary Jane Watson")).toBe("MW");
  });

  it("uses a GitHub avatar and nothing else (the page's CSP only allows that host)", () => {
    expect(avatarUrl({ avatar_url: "https://avatars.githubusercontent.com/u/1?v=4" })).toBe("https://avatars.githubusercontent.com/u/1?v=4");
    for (const v of ["http://avatars.githubusercontent.com/u/1", "https://evil.com/a.png", "javascript:alert(1)", "", undefined, 5, "https://avatars.githubusercontent.com.evil.com/x"]) expect(avatarUrl({ avatar_url: v })).toBeNull();
    expect(avatarUrl(undefined)).toBeNull();
  });
});
