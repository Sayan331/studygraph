export type NoteBlock =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "list"; items: { marker: string; text: string }[] };

const ITEM = /^(-|•|\*|\d{1,3}[.)]) +(.*)$/;
const OPENS = /[([{:]$/;
const CLOSES = /^[)\]}]/;

export function noteBlocks(note: string): NoteBlock[] {
  const blocks: NoteBlock[] = [];
  for (const line of note.split(/\r?\n/)) {
    if (!line.trim()) continue;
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

const CODE_START = /^(def |class |import |from \S+ import |for .+:$|create |insert |select |with \S+ as |@\w|[A-Za-z_]\w* ?= ?\S|[a-z_]+(,[a-z_]+)+$)/;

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
