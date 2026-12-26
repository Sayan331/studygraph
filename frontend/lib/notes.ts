/**
 * notes.ts - reads the layout of a written note: paragraphs, lists and indented code (no React, unit-tested).
 * Why: a note is plain text with one line per paragraph or list item. Shown as one block it is hard to read. Every line is kept as written;
 * this only says which lines belong together, so the screen can space paragraphs and indent lists.
 */
export type NoteBlock =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }                                  // indented lines, with the line that opens them; shown exactly as written
  | { kind: "list"; items: { marker: string; text: string }[] };     // marker is what the note wrote: "-" or "3."

const ITEM = /^(-|•|\*|\d{1,3}[.)]) +(.*)$/;
const OPENS = /[([{:]$/;                                            // "def f(x):" or "Pipeline([" : the indented lines belong to it
const CLOSES = /^[)\]}]/;

export function noteBlocks(note: string): NoteBlock[] {
  const blocks: NoteBlock[] = [];
  for (const line of note.split(/\r?\n/)) {
    if (!line.trim()) continue;                                     // blocks are spaced by the screen, so a blank line adds nothing
    const last = blocks.at(-1);
    const item = ITEM.exec(line);
    if (/^\s/.test(line)) {
      if (last?.kind === "code") last.text += `\n${line}`;
      else if (last?.kind === "text" && OPENS.test(last.text)) blocks[blocks.length - 1] = { kind: "code", text: `${last.text}\n${line}` };
      else blocks.push({ kind: "code", text: line });
    } else if (last?.kind === "code" && CLOSES.test(line)) last.text += `\n${line}`;
    else if (item) {
      const entry = { marker: item[1]!, text: item[2]! };
      if (last?.kind === "list") last.items.push(entry);
      else blocks.push({ kind: "list", items: [entry] });
    } else blocks.push({ kind: "text", text: line });
  }
  return blocks;
}
