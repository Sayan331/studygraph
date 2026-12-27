"use client";
/**
 * Projects.tsx - the "Projects" page: the projects already added, and adding one from a public repository or from a description.
 * Why: interview questions about your own work need no roadmap, so this is its own screen. Before anything is sent, the page says what will be
 * read, what is removed first, who receives the text and what it costs.
 */
import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { createProject, listProjects, listRepos, type NewProject } from "@/lib/api";
import { createdLabel } from "@/lib/myRoadmaps";
import { DESCRIPTION_FIELDS, sentNotice } from "@/lib/projects";
import { llmHeaders, useSettings } from "@/lib/settings";

const field = "mt-1 block w-full rounded-lg border border-line-strong bg-transparent px-3 py-2 text-white placeholder:text-muted/70";
const tab = (on: boolean) => `rounded-full border px-4 py-1.5 text-sm ${on ? "border-accent bg-accent/20 text-white" : "border-line-strong text-muted"}`;

function AddProject() {
  const router = useRouter();
  const provider = useSettings((s) => s.provider);
  const keySet = useSettings((s) => Boolean(s.keys[s.provider]));
  const [kind, setKind] = useState<"repo" | "description">("repo");
  const [user, setUser] = useState("");
  const [repo, setRepo] = useState("");
  const [part, setPart] = useState("");
  const [name, setName] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const repos = useMutation({ mutationFn: () => listRepos(user) });
  const add = useMutation({
    mutationFn: () => {
      const body: NewProject = kind === "repo" ? { kind, repo, my_part: part } : { kind, name, answers };
      return createProject(body, llmHeaders(useSettings.getState()));
    },
    onSuccess: (created) => router.push(`/projects/${created.project_id}`),
  });
  const complete = kind === "repo" ? repo.trim().length > 0 : name.trim().length > 0 && DESCRIPTION_FIELDS.every((f) => !f.required || (answers[f.key] ?? "").trim());
  return (
    <section aria-labelledby="h-add" className="card p-5">
      <h2 id="h-add" className="text-xl font-normal tracking-[-0.025em]">Add a project</h2>
      <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Where the project is">
        <button type="button" className={tab(kind === "repo")} aria-pressed={kind === "repo"} onClick={() => setKind("repo")}>A GitHub repository</button>
        <button type="button" className={tab(kind === "description")} aria-pressed={kind === "description"} onClick={() => setKind("description")}>Describe a project</button>
      </div>

      {kind === "repo" ? (
        <div className="mt-4 space-y-4">
          <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (user.trim()) repos.mutate(); }}>
            <label className="block min-w-48 flex-1 text-sm">GitHub user name
              <input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="off" spellCheck={false} className={field} />
            </label>
            <button type="submit" className="btn-secondary btn-sm" disabled={!user.trim() || repos.isPending}>{repos.isPending ? "Looking…" : "List public repositories"}</button>
          </form>
          {repos.isError && <p role="alert" className="text-sm text-bad">{repos.error.message}</p>}
          {repos.data && repos.data.length === 0 && <p className="text-sm text-muted">No public repository under that name.</p>}
          {repos.data && repos.data.length > 0 && (
            <ul className="max-h-72 space-y-2 overflow-y-auto" aria-label="Public repositories">
              {repos.data.map((r) => (
                <li key={r.full_name}>
                  <label className={`flex cursor-pointer gap-3 rounded-xl border p-3 ${repo === r.full_name ? "border-accent" : "border-line"}`}>
                    <input type="radio" name="repo" checked={repo === r.full_name} onChange={() => setRepo(r.full_name)} className="mt-1" />
                    <span className="min-w-0">
                      <span className="block break-words font-medium">{r.name}</span>
                      {r.description && <span className="block break-words text-sm text-muted">{r.description}</span>}
                      <span className="block text-xs text-muted">{[r.language, r.fork ? "fork" : ""].filter(Boolean).join(" · ")}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          )}
          <label className="block text-sm">Or paste the repository&apos;s address
            <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/name/project" autoComplete="off" spellCheck={false} className={field} />
          </label>
          <label className="block text-sm">Your part (optional)
            <textarea value={part} onChange={(e) => setPart(e.target.value)} maxLength={600} rows={3} className={field}
              placeholder="For example: I wrote the search in backend/core. Ignore frontend/." />
          </label>
        </div>
      ) : (
        <div className="mt-4 space-y-4">
          <label className="block text-sm">Project name
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} className={field} />
          </label>
          {DESCRIPTION_FIELDS.map((f) => (
            <label key={f.key} className="block text-sm">{f.label}{f.required ? "" : " (optional)"}
              <textarea value={answers[f.key] ?? ""} onChange={(e) => setAnswers((a) => ({ ...a, [f.key]: e.target.value }))} maxLength={2000} rows={3} className={field} />
            </label>
          ))}
        </div>
      )}

      <ul className="mt-5 list-disc space-y-1 pl-5 text-sm text-muted" aria-label="Before you start">
        {sentNotice(kind, provider).map((line) => <li key={line}>{line}</li>)}
      </ul>
      {!keySet && <p role="alert" className="mt-4 rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm">You have not set an API key yet. <Link href="/settings" className="underline">Open Settings</Link> to add one (Gemini has a free option).</p>}
      {add.isError && <p role="alert" className="mt-4 rounded-lg border border-bad/60 p-3 text-sm">{add.error.message}</p>}
      <button type="button" className="btn-primary mt-4" disabled={!keySet || !complete || add.isPending} onClick={() => add.mutate()}>
        {add.isPending ? "Starting…" : "Read it and write questions"}
      </button>
    </section>
  );
}

export function Projects() {
  const q = useQuery({ queryKey: ["projects"], queryFn: listProjects });
  if (q.isPending) return <p role="status" className="text-muted">Loading your projects…</p>;
  if (q.isError) return (
    <div role="alert" className="card p-5">
      <p>{q.error.message}</p>
      <button type="button" onClick={() => void q.refetch()} className="btn-secondary btn-sm mt-3">Try again</button>
    </div>
  );
  const { projects, max_projects: most } = q.data;
  return (
    <div className="space-y-8">
      {projects.length > 0 && (
        <ul className="space-y-3" aria-label="Your projects">
          {projects.map((p) => (
            <li key={p.id}>
              <Link href={`/projects/${p.id}`} className="card block p-5 transition-colors hover:border-line-strong">
                <span className="block break-words text-xl font-medium leading-snug tracking-[-0.02em]">{p.name}</span>
                <span className="mt-1 block text-sm text-muted">
                  {p.kind === "repo" ? "From GitHub" : "From your description"} · {p.questions === 1 ? "1 question" : `${p.questions} questions`} · {createdLabel(p.created_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      {projects.length >= most
        ? <p className="card p-5 text-sm text-muted">You have {most} projects, which is the most. <Link href="/settings/data" className="underline">Delete one</Link> to add another.</p>
        : <AddProject />}
    </div>
  );
}
