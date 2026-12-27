/** format.test.ts - timestamps and links. */
import { describe, expect, it } from "vitest";
import { clock, safeHref, youtubeUrl } from "@/lib/format";

describe("format", () => {
  it("formats minutes and hours", () => {
    expect(clock(75.4)).toBe("1:15");
    expect(clock(0)).toBe("0:00");
    expect(clock(3725)).toBe("1:02:05");
  });
  it("links to the exact second", () => expect(youtubeUrl("abc", 76.72)).toBe("https://www.youtube.com/watch?v=abc&t=76s"));
  it("only allows http(s) links", () => {
    expect(safeHref("https://x.org/a")).toBe("https://x.org/a");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(safeHref("")).toBeNull();
  });
});
