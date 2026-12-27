"use client";
/**
 * MyData.tsx - the "My data" page: what the server stores for each roadmap, and the two ways to delete it.
 * Why: a learner must be able to remove what they gave us. Deleting cannot be undone, so both buttons open a box that says what goes and what
 * stays before anything is sent; "Delete everything" also waits until the word DELETE is typed there, so one stray click or Enter cannot do it.
 * The server decides what may be deleted; this page only shows it.
 * While Projects is switched off the page does not speak of projects, unless some are stored: what is stored is always listed.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { deleteEverything, deleteRoadmapContent, getMyData } from "@/lib/api";
import { useHealth } from "@/lib/health";
import { createdLabel } from "@/lib/myRoadmaps";
import { CONFIRM_WORD, deletedLine, KEPT_ALWAYS, KEPT_EVERYTHING, otherTicksLine, protectedNote, storedLines } from "@/lib/myData";
import type { StoredRoadmap } from "@/lib/schemas";

type Target = { everything: true } | { everything: false; roadmap: StoredRoadmap };

const danger = "btn-secondary btn-sm !border-bad/60 !text-bad";

function Confirm({ target, withProjects, onClose, onDeleted }: { target: Target; withProjects: boolean; onClose: () => void; onDeleted: (message: string) => void }) {
  const box = useRef<HTMLDialogElement>(null);
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  const confirmed = !target.everything || typed.trim() === CONFIRM_WORD;
  useEffect(() => { if (!box.current?.open) box.current?.showModal(); }, []);
  const run = useMutation({
    mutationFn: () => (target.everything ? deleteEverything() : deleteRoadmapContent(target.roadmap.id)),
    onSuccess: () => {
      // Whatever this browser still remembers of the roadmaps must go too, or a page opened next would show deleted content.
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "my-data" && q.queryKey[0] !== "models" });
      onDeleted(target.everything ? "Everything that could be deleted has been deleted." : target.roadmap.is_project ? "The project has been deleted." : "The roadmap's content has been deleted.");
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: ["my-data"] }),
  });
  const kept = target.everything ? KEPT_EVERYTHING : KEPT_ALWAYS;
  return (
    <dialog ref={box} aria-labelledby="confirm-title" onClose={onClose} onCancel={(e) => { if (run.isPending) e.preventDefault(); }}
      className="m-auto max-h-[85dvh] w-[min(34rem,calc(100vw-2rem))] overflow-y-auto rounded-3xl border border-line-strong bg-panel p-6 text-white backdrop:bg-black/70">
      <h2 id="confirm-title" className="text-2xl font-normal tracking-[-0.03em]">{target.everything ? "Delete everything?" : target.roadmap.is_project ? "Delete this project?" : "Delete this roadmap's content?"}</h2>
      {!target.everything && <p className="mt-2 font-medium first-letter:uppercase">{target.roadmap.title}</p>}
      <p className="mt-3 text-bad">This cannot be undone.</p>
      <h3 className="mt-4 text-sm font-medium">Removed</h3>
      <p className="mt-1 text-sm text-muted">
        {target.everything
          ? withProjects
            ? "Every roadmap and project of yours that is not public: titles, what you typed, study profiles, modules, concepts, learning paths, chosen videos, quotes, questions and answers. All your ticks, also the ones on public roadmaps."
            : "Every roadmap of yours that is not public: titles, what you typed, study profiles, modules, concepts, learning paths and chosen videos. All your ticks, also the ones on public roadmaps."
          : target.roadmap.is_project
            ? "Its name, what you typed about it, what was found with the quotes, and all its questions and answers."
            : "Its title, what you typed, the study profile, modules, concepts, learning path, chosen videos and your ticks on it."}
      </p>
      <h3 className="mt-4 text-sm font-medium">Kept</h3>
      <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-muted">{kept.map((line) => <li key={line}>{line}</li>)}</ul>
      <p className="mt-3 text-sm text-muted">What was already sent to your AI provider cannot be taken back.</p>
      {target.everything && (
        <label className="mt-4 block text-sm">
          Type <strong className="font-semibold tracking-wide">{CONFIRM_WORD}</strong> to confirm
          <input value={typed} onChange={(e) => setTyped(e.target.value)} disabled={run.isPending} autoComplete="off" autoCapitalize="characters"
            spellCheck={false} className="mt-1 block w-full rounded-lg border border-line-strong bg-transparent px-3 py-2 text-white" />
        </label>
      )}
      {run.isError && <p role="alert" className="mt-4 rounded-lg border border-bad/60 p-3 text-sm">{run.error.message}</p>}
      <div className="mt-6 flex flex-wrap justify-end gap-3">
        <button type="button" className="btn-secondary btn-sm" disabled={run.isPending} onClick={() => box.current?.close()}>Cancel</button>
        <button type="button" className={danger} disabled={run.isPending || !confirmed} onClick={() => run.mutate()}>
          {run.isPending ? "Deleting…" : target.everything ? "Yes, delete everything" : "Yes, delete it"}
        </button>
      </div>
    </dialog>
  );
}

function StoredCard({ r, canDelete, onDelete }: { r: StoredRoadmap; canDelete: boolean; onDelete: () => void }) {
  const date = createdLabel(r.created_at);
  return (
    <li className="card p-5" aria-label={r.title}>
      <h3 className="text-xl font-medium leading-snug tracking-[-0.02em] first-letter:uppercase">{r.title}</h3>
      {date && <p className="mt-1 text-xs text-muted">Created <time dateTime={r.created_at}>{date}</time></p>}
      <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-muted">{storedLines(r).map((line) => <li key={line}>{line}</li>)}</ul>
      {r.is_project && r.projects[0] && <p className="mt-3 text-sm"><Link href={`/projects/${r.projects[0].id}`} className="underline">Open the project</Link> to see the quotes and answers.</p>}
      {r.kept === ""
        ? <button type="button" className={`${danger} mt-4`} disabled={!canDelete} onClick={onDelete}>{r.is_project ? "Delete this project" : "Delete this roadmap's content"}</button>
        : <p className="mt-4 text-sm text-accent-text">{protectedNote(r.kept)}</p>}
    </li>
  );
}

export function MyData() {
  const q = useQuery({ queryKey: ["my-data"], queryFn: getMyData });
  const [target, setTarget] = useState<Target | null>(null);
  const [message, setMessage] = useState("");
  const projectsOn = useHealth().data?.projects === true;
  if (q.isPending) return <p role="status" className="text-muted">Loading what is stored…</p>;
  if (q.isError) return (
    <div role="alert" className="card p-5">
      <p>{q.error.message}</p>
      <button type="button" onClick={() => void q.refetch()} className="btn-secondary btn-sm mt-3">Try again</button>
    </div>
  );
  const { roadmaps, can_delete: canDelete, other_ticks: otherTicks, deleted } = q.data;
  const ask = (t: Target) => { setMessage(""); setTarget(t); };
  const anything = otherTicks > 0 || roadmaps.some((r) => r.kept === "" || r.ticks > 0);
  const own = roadmaps.filter((r) => !r.is_project);
  const projects = roadmaps.filter((r) => r.is_project);
  const withProjects = projectsOn || roadmaps.some((r) => r.is_project || r.projects.length > 0);
  const cards = (list: StoredRoadmap[], label: string) => (
    <ul className="mt-3 space-y-4" aria-label={label}>
      {list.map((r) => <StoredCard key={r.id} r={r} canDelete={canDelete} onDelete={() => ask({ everything: false, roadmap: r })} />)}
    </ul>
  );
  return (
    <div className="space-y-8">
      <p role="status" className={message ? "rounded-lg border border-ok/60 p-3 text-sm" : "sr-only"}>{message}</p>
      {!canDelete && <p className="rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm">Deleting is not switched on yet on this server.</p>}
      <section aria-labelledby="h-stored">
        <h2 id="h-stored" className="text-xl font-normal tracking-[-0.025em]">Your roadmaps</h2>
        {own.length === 0
          ? <p className="mt-3 text-muted">No roadmap of yours is stored. <Link href="/new" className="underline">Build one</Link>.</p>
          : cards(own, "Stored roadmaps")}
        {otherTicks > 0 && <p className="mt-3 text-sm text-muted">{otherTicksLine(otherTicks)}</p>}
        {deleted > 0 && <p className="mt-3 text-sm text-muted">{deletedLine(deleted, withProjects)}</p>}
      </section>
      {projects.length > 0 && (
        <section aria-labelledby="h-projects">
          <h2 id="h-projects" className="text-xl font-normal tracking-[-0.025em]">Your projects</h2>
          {cards(projects, "Stored projects")}
        </section>
      )}
      <section aria-labelledby="h-key" className="text-sm text-muted">
        <h2 id="h-key" className="text-xl font-normal tracking-[-0.025em] text-white">On this device</h2>
        <p className="mt-2">Your API key is kept only in this browser. Deleting here does not touch it; remove it in <Link href="/settings" className="underline">Settings</Link>.</p>
      </section>
      <section aria-labelledby="h-all" className="card border-bad/40 p-5">
        <h2 id="h-all" className="text-xl font-normal tracking-[-0.025em]">Delete everything</h2>
        <p className="mt-2 text-sm text-muted">Empties all your roadmaps{withProjects && " and projects"} and removes your ticks and study profiles. Public and curated roadmaps are left alone. Empty rows with dates and counts are kept, and so are database backups made by hand.</p>
        <button type="button" className={`${danger} mt-4`} disabled={!canDelete || !anything} onClick={() => ask({ everything: true })}>Delete everything</button>
      </section>
      {target && <Confirm target={target} withProjects={withProjects} onClose={() => setTarget(null)} onDeleted={(text) => { setMessage(text); setTarget(null); }} />}
    </div>
  );
}
