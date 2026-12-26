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

/** How a line of code starts in the roadmap's practice texts (lower case, so a sentence starting "With ..." is not taken for SQL). */
const CODE_START = /^(def |class |import |from \S+ import |for .+:$|create |insert |select |with \S+ as |@\w|[A-Za-z_]\w* ?= ?\S|[a-z_]+(,[a-z_]+)+$)/;

/** Practice instructions are prose, then sometimes code after an empty line, with its own empty lines and unindented lines. A paragraph (the
 * text between empty lines) that starts like code or has an indented line is code; neighbouring ones stay together, exactly as written. */
export function practiceBlocks(text: string): NoteBlock[] {
  const blocks: NoteBlock[] = [];
  let code: string[] = [];
  const flush = () => { if (code.length) { blocks.push({ kind: "code", text: code.join("\n\n") }); code = []; } };
  for (const part of text.replace(/\r\n/g, "\n").split(/\n\s*\n/)) {
    const paragraph = part.replace(/^\n+|\s+$/g, "");
    if (!paragraph) continue;
    const lines = paragraph.split("\n");
    if (CODE_START.test(lines[0]!) || lines.some((l) => /^\s/.test(l))) code.push(paragraph);
    else { flush(); blocks.push(...noteBlocks(paragraph)); }
  }
  flush();
  return blocks;
}
