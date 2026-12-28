"use client";
/**
 * PackScreen.tsx - the prompt pack of one roadmap: its subjects in parts, each with a prompt to copy and a box for the answer.
 * Why: a learner whose own ChatGPT or Claude chat writes the notes works one part at a time. The whole prompt is shown before it is copied, and
 * after an answer is added the screen says which topics went in, which did not and why, with a ready message to paste back into the chat.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { RequireAuth } from "./RequireAuth";
import { getPack, getPackPrompt, sendPack } from "@/lib/api";
import { noVideos, partDone, resultLine, stageLine, type PackPart, type PackProblem, type PackResult } from "@/lib/pack";
import { STATE_WORDS } from "@/lib/subjects";

const box = "mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 font-mono text-xs leading-relaxed";

function Copy({ text, label, from, tip }: { text: string; label: string; from: React.RefObject<HTMLTextAreaElement | null>; tip?: string }) {
  const [said, setSaid] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setSaid("Copied.");
    } catch {
      from.current?.select();                                       // no clipboard here: leave the text selected to copy by hand
      setSaid("The text is selected: copy it by hand.");
    }
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button type="button" onClick={() => void copy()} className="btn-secondary btn-sm">{label}</button>
      {tip && <span className="text-sm text-muted">{tip}</span>}
      <span role="status" className="text-sm text-muted">{said}</span>
    </span>
  );
}

function Problems({ title, items }: { title: string; items: PackProblem[] }) {
  if (items.length === 0) return null;
  return (
    <div className="mt-3">
      <h4 className="text-sm font-medium">{title}</h4>
      <ul className="mt-1 space-y-2 text-sm">
        {items.map((p) => (
          <li key={p.id} className="break-words"><b>{p.title || p.id}</b>
            <ul className="ml-4 list-disc text-muted">{p.messages.map((m) => <li key={m} className="break-words">{m}</li>)}</ul></li>
        ))}
      </ul>
    </div>
  );
}

function Outcome({ result }: { result: PackResult }) {
  const fix = useRef<HTMLTextAreaElement>(null);
  return (
    <div className="mt-3 border-t border-line pt-3" data-testid="pack-result">
      <p role="status" className="font-medium">{resultLine(result)}</p>
      {result.general.length > 0 && <ul className="mt-1 text-sm text-bad">{result.general.map((g) => <li key={g} className="break-words">The answer: {g}.</li>)}</ul>}
      {result.shared_videos.map((line) => <p key={line} className="mt-1 break-words text-sm text-muted">{line}</p>)}
      <Problems title="Not added" items={result.problems} />
      <Problems title="Added, but a video was left out" items={result.videos_left_out} />
      <Problems title="Added, but worth a look" items={result.hints} />
      {result.fix_message && (
        <div className="mt-3">
          <label htmlFor="fix" className="text-sm font-medium">Paste this back into your chat</label>
          <textarea id="fix" ref={fix} readOnly rows={8} className={box} value={result.fix_message} />
          <div className="mt-2"><Copy text={result.fix_message} label="Copy the fix-this message" from={fix} /></div>
        </div>
      )}
    </div>
  );
}

function Part({ roadmapId, stage, part, maxBytes }: { roadmapId: string; stage: string; part: PackPart; maxBytes: number }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [answer, setAnswer] = useState("");
  const [fileNote, setFileNote] = useState("");
  const prompt = useQuery({ queryKey: ["pack-prompt", roadmapId, stage, part.number], queryFn: () => getPackPrompt(roadmapId, stage, part.number), enabled: open, retry: false });
  const shown = useRef<HTMLTextAreaElement>(null);
  const send = useMutation({
    mutationFn: () => sendPack(roadmapId, stage, part.number, answer),
    onSuccess: (r) => {
      if (r.added.length === 0) return;
      setAnswer("");
      for (const key of ["pack", "pack-prompt", "stages", "stage", "roadmap", "path", "plan"]) void qc.invalidateQueries({ queryKey: [key, roadmapId] });
    },
  });
  const id = `${stage}-${part.number}`;

  async function read(input: HTMLInputElement) {
    const file = input.files?.[0];
    input.value = "";                                               // the same file may be chosen again after a fix
    if (!file) return;
    if (file.size > maxBytes) return setFileNote(`That file is too large (at most ${Math.floor(maxBytes / 1000)} KB).`);
    setFileNote(`Read ${file.name}. Press "Check and add".`);
    setAnswer(await file.text());
  }

  const done = partDone(part), Icon = open ? ChevronDown : ChevronRight;
  return (
    <li className="rounded-2xl border border-line bg-panel p-4" data-testid="pack-part">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 text-left">
        <Icon size={18} className="shrink-0" aria-hidden />
        <span className="min-w-0 flex-1"><span className="font-medium">Part {part.number}</span>
          <span className="block text-xs text-muted">{part.topics.length} topics · {done} of {part.topics.length} with notes</span>
          {noVideos(part) && <span className="mt-1 block text-sm text-muted">No videos in this part yet: turn on web search in your chat and send the prompt again.</span>}</span>
        {done === part.topics.length && <Check size={18} className="shrink-0 text-ok" aria-label="all have notes" />}
      </button>
      {open && (
        <div className="mt-3">
          <ul className="space-y-0.5 text-sm text-muted">
            {part.topics.map((t) => <li key={t.id} className="flex items-start gap-2"><span aria-hidden className="w-4 shrink-0">{t.done ? "✓" : "·"}</span><span className="min-w-0 break-words">{t.title}{t.done && <span className="sr-only"> (has notes)</span>}</span></li>)}
          </ul>
          <h3 className="mt-4 text-sm font-medium">1. Copy this prompt into your chat</h3>
          {prompt.isPending && <p role="status" className="mt-1 text-sm text-muted">Writing the prompt…</p>}
          {prompt.isError && <p role="alert" className="mt-1 text-sm text-bad">{prompt.error.message}</p>}
          {prompt.data && (
            <>
              <textarea ref={shown} readOnly rows={10} aria-label={`Prompt for part ${part.number}`} className={box} value={prompt.data.prompt} />
              <div className="mt-2"><Copy text={prompt.data.prompt} label="Copy prompt" from={shown} tip="Turn on web search in your chat first, so it can find videos." /></div>
            </>
          )}
          <h3 className="mt-4 text-sm font-medium"><label htmlFor={`answer-${id}`}>2. Paste your chat&apos;s answer</label></h3>
          <textarea id={`answer-${id}`} rows={6} className={box} value={answer} onChange={(e) => { setAnswer(e.target.value); setFileNote(""); }} />
          <label className="mt-2 block text-sm text-muted">or upload it as a file
            <input type="file" accept=".json,.txt,.md,application/json,text/plain" onChange={(e) => void read(e.target)} className="mt-1 block w-full text-sm" /></label>
          {fileNote && <p role="status" className="mt-1 text-sm text-muted">{fileNote}</p>}
          <button type="button" disabled={!answer.trim() || send.isPending} onClick={() => send.mutate()} className="mt-3 inline-flex items-center gap-2 btn-primary disabled:opacity-40">
            {send.isPending && <Loader2 size={18} className="animate-spin" aria-hidden />}Check and add</button>
          {send.isPending && <p role="status" className="mt-1 text-sm text-muted">Checking every video and page. This can take a minute.</p>}
          {send.isError && <p role="alert" className="mt-2 text-sm text-bad">{send.error.message}</p>}
          {send.data && !send.isPending && <Outcome result={send.data} />}
        </div>
      )}
    </li>
  );
}

function Pack({ id }: { id: string }) {
  const pack = useQuery({ queryKey: ["pack", id], queryFn: () => getPack(id), retry: false });
  return (
    <div className="mx-auto max-w-2xl px-4 py-6">
      <p className="text-sm"><Link href={`/c/${id}`} className="underline decoration-line underline-offset-2 hover:text-white">Back to the roadmap</Link></p>
      <h1 className="mt-3 text-2xl font-normal tracking-[-0.03em]">Write the notes with your own chat</h1>
      <p className="mt-2 text-sm text-muted">Do one part at a time, in ChatGPT or Claude. StudyGraph checks every video and link before it adds anything, and
        your ticks stay if you upload a part again. What you paste stays private to you.</p>
      {pack.isPending && <p role="status" className="mt-6 text-muted">Loading…</p>}
      {pack.isError && <p role="alert" className="mt-6 rounded-lg border border-line bg-panel p-4">{pack.error.message}</p>}
      {pack.data?.stages.length === 0 && <p className="mt-6 text-muted">Every subject here is prepared already: there is nothing to write.</p>}
      {pack.data?.stages.map((s) => (
        <section key={s.stage} className="mt-8" aria-label={s.title}>
          <h2 className="text-lg font-medium">{s.title}</h2>
          <p className="text-sm text-muted">{s.parts.length > 0 ? stageLine(s) : `${STATE_WORDS[s.state]}. Its parts appear when it is planned.`}</p>
          <ul className="mt-3 space-y-3">{s.parts.map((p) => <Part key={p.number} roadmapId={id} stage={s.stage} part={p} maxBytes={pack.data!.max_upload_bytes} />)}</ul>
        </section>
      ))}
    </div>
  );
}

export function PackScreen({ id }: { id: string }) {
  return <RequireAuth><Pack id={id} /></RequireAuth>;
}
