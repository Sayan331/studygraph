import { describe, expect, it } from "vitest";
import { noVideos, partDone, resultLine, stageLine } from "@/lib/pack";
import { fromChat } from "@/lib/subjects";

const topic = (done: boolean, video = false) => ({ id: String(Math.random()), title: "t", done, video });
const parts = (n: number) => Array.from({ length: n }, (_, i) => ({ number: i + 1, topics: [] }));

describe("the prompt pack's sentences", () => {
  it("says how many parts and how many have notes", () => {
    expect(stageLine({ topics: 26, written: 0, parts: parts(4) })).toBe("26 topics in 4 parts. None has notes yet.");
    expect(stageLine({ topics: 26, written: 1, parts: parts(4) })).toBe("26 topics in 4 parts. 1 has notes.");
    expect(stageLine({ topics: 8, written: 8, parts: parts(1) })).toBe("8 topics in 1 part. All have notes.");
    expect(partDone({ number: 1, topics: [topic(true), topic(false), topic(true)] })).toBe(2);
  });

  it("says what an answer did", () => {
    const bad = { id: "a", title: "A", messages: ["x"] };
    expect(resultLine({ added: [], problems: [], videos_left_out: [] })).toBe("Nothing was added.");
    expect(resultLine({ added: [topic(true), topic(true)], problems: [bad], videos_left_out: [] })).toBe("2 topics added. 1 topic needs fixing.");
    expect(resultLine({ added: [topic(true), topic(true)], problems: [], videos_left_out: [bad] })).toBe("2 topics added. 1 of those added had a video left out.");
  });

  it("says when a part with notes has no video at all", () => {
    const part = (...topics: ReturnType<typeof topic>[]) => ({ number: 1, topics });
    expect(noVideos(part(topic(false), topic(false)))).toBe(false);
    expect(noVideos(part(topic(true), topic(false)))).toBe(true);
    expect(noVideos(part(topic(true), topic(true, true)))).toBe(false);
  });
});

describe("which stages the learner's chat writes", () => {
  const plan = (writer: "chat" | "studygraph") => ({ writer, subjects: [{ stage: "planned", prepared: null }, { stage: "core", prepared: { subject: "rag", title: "RAG", version: 1, published_on: "2026-12-01" } }] }) as never;

  it("is only the planned subjects of a chat roadmap", () => {
    expect(fromChat(plan("chat"), "planned")).toBe(true);
    expect(fromChat(plan("chat"), "core")).toBe(false);
    expect(fromChat(plan("studygraph"), "planned")).toBe(false);
    expect(fromChat(null, "planned")).toBe(false);
  });
});
