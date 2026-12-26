/** notes.test.ts - a note's layout is read without changing a line of it. */
import { describe, expect, it } from "vitest";
import { noteBlocks, type NoteBlock } from "../../lib/notes";

const lines = (blocks: NoteBlock[]) => blocks.flatMap((b) => (b.kind === "list" ? b.items.map((i) => `${i.marker} ${i.text}`) : b.text.split("\n")));

const NOTE = [
  "Plant in this order.",
  "1. Loosen the soil.",
  "2. Water what is left dry.",
  "Things to keep together:",
  "- A smaller pot needs more water.",
  "- Keep seeds cool.",
  "def days(bed):",
  "    if bed is empty: return 0",
  "",
  "garden = Plot([",
  "    (\"sow\", Seeds())",
  "])",
  "- 2 is a list item too, and 3.5 at the start of a line is not one.",
  "3.5 cups.",
].join("\n");

describe("noteBlocks", () => {
  it("groups lists and indented code, and keeps every line as written", () => {
    const blocks = noteBlocks(NOTE);
    expect(blocks.map((b) => b.kind)).toEqual(["text", "list", "text", "list", "code", "code", "list", "text"]);
    expect(lines(blocks)).toEqual(NOTE.split("\n").filter((l) => l.trim()));
  });

  it("keeps the number an item was written with", () => {
    const list = noteBlocks("4. Add a spoon of it.\n5. Stir.")[0];
    expect(list).toEqual({ kind: "list", items: [{ marker: "4.", text: "Add a spoon of it." }, { marker: "5.", text: "Stir." }] });
  });

  it("does not put a sentence ending in a colon into the code after it, unless the code is indented under it", () => {
    expect(noteBlocks("Pots need care:\nbed = make()").map((b) => b.kind)).toEqual(["text", "text"]);
  });

  it("returns nothing for an empty note", () => expect(noteBlocks(" \n\n")).toEqual([]));
});
