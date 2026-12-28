"use client";
/**
 * ProjectScreen.tsx - one project: progress while it is read, then the six chains of questions with their answers folded.
 * Why: the answers are for saying out loud, so they stay closed until asked for, and each one shows where it comes from: a label set by the
 * server and links to the exact lines. On a laptop the chains are on the left; on a phone the list of chains comes first, then one chain.
 * Everything from a repository or a model is shown as plain text; only links to github.com are clickable.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { continueProject, getProject, giveReason, moreQuestions } from "@/lib/api";
import { BLANKS_HINT, droppedLine, isWorking, KEPT_WORDS, labelText, missingReason, moreCost, NOTHING_NEW, nothingNewTitles, PROJECT_STEPS, projectStep, safeLink, splitBlanks, written } from "@/lib/projects";
import type { ProjectQuestion, ProjectView } from "@/lib/schemas";
import { llmHeaders, useSettings } from "@/lib/settings";

type Chain = ProjectView["chains"][number];
const pill = "inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs";
const tone = { repo_says: "border-ok/60 text-ok", seen_in_code: "border-line-strong text-accent-text", no_reason: "border-warn/60 text-warn" };

function Source({ link }: { link: { text: string; url: string | null } }) {
  const url = safeLink(link.url);
  return url
    ? <a href={url} target="_blank" rel="noopener noreferrer" className="break-all underline">{link.text}</a>
    : <span className="break-words">{link.text}</span>;
}

function MyReason({ projectId, q }: { projectId: string; q: ProjectQuestion }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const rewrite = useMutation({
    mutationFn: () => giveReason(projectId, q.id, reason, llmHeaders(useSettings.getState())),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["project", projectId] }); setOpen(false); setReason(""); },
  });
  if (!open) return <button type="button" className="btn-secondary btn-sm mt-4" onClick={() => setOpen(true)}>My real reason was…</button>;
  return (
    <form className="mt-4" onSubmit={(e) => { e.preventDefault(); if (reason.trim().length >= 3) rewrite.mutate(); }}>
      <label className="block text-sm">My real reason was…
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={600} rows={3}
          className="mt-1 block w-full rounded-lg border border-line-strong bg-transparent px-3 py-2 text-white" />
      </label>
      <p className="mt-1 text-xs text-muted">Your words become the answer, with only grammar and order put right. 1 model call with your key.</p>
      {rewrite.isError && <p role="alert" className="mt-2 text-sm text-bad">{rewrite.error.message}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        <button type="submit" className="btn-secondary btn-sm" disabled={reason.trim().length < 3 || rewrite.isPending}>{rewrite.isPending ? "Rewriting…" : "Rewrite the answer"}</button>
        <button type="button" className="btn-secondary btn-sm" disabled={rewrite.isPending} onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>
  );
}

function Question({ project, chain, q }: { project: ProjectView; chain: string; q: ProjectQuestion }) {
  const label = labelText(q.label, project.kind);
  const missing = q.my_reason ? null : missingReason(q.label, chain, project.kind);
  const parts = splitBlanks(q.answer);
  return (
    <li className="card p-4 sm:p-5">
      <details className="group">
        <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">
          <span className="block break-words font-medium leading-snug">{q.question}</span>
          <span className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted">
            {q.my_reason ? <span className={`${pill} border-ok/60 text-ok`}>Your reason</span> : label && q.label && <span className={`${pill} ${tone[q.label]}`}>{label}</span>}
            <span aria-hidden className="group-open:hidden">Show the answer</span><span aria-hidden className="hidden group-open:inline">Hide the answer</span>
          </span>
        </summary>
        <div className="mt-3 border-t border-line pt-3">
          {missing && <><p className="text-sm text-warn">{missing}</p><p className="mt-2 text-sm font-medium">An honest way to defend it</p></>}
          <p className="mt-1 whitespace-pre-line break-words">
            {parts.map((part, i) => (part.blank ? <mark key={i} className="rounded bg-warn/15 px-1 text-warn">{part.text}</mark> : <span key={i}>{part.text}</span>))}
          </p>
          {parts.some((part) => part.blank) && <p className="mt-2 text-xs text-muted">{BLANKS_HINT}</p>}
          {q.my_reason === q.answer && <p className="mt-2 text-xs text-muted">{KEPT_WORDS}</p>}
          {q.my_reason && <p className="mt-3 break-words text-sm text-muted">You said: {q.my_reason}</p>}
          {q.interviewer_checks && <p className="mt-3 break-words text-sm text-muted"><span className="text-white">What the interviewer checks: </span>{q.interviewer_checks}</p>}
          {q.common_mistake && <p className="mt-2 break-words text-sm text-muted"><span className="text-white">A common mistake: </span>{q.common_mistake}</p>}
          {q.links.length > 0 && (
            <ul className="mt-3 space-y-1 text-sm text-muted" aria-label="Where this comes from">
              {q.links.map((l, i) => <li key={`${l.text}-${i}`}><Source link={l} /></li>)}
            </ul>
          )}
          {q.can_give_reason && <MyReason projectId={project.id} q={q} />}
        </div>
      </details>
    </li>
  );
}

function NothingNew({ project, chain }: { project: ProjectView; chain: Chain }) {
  return project.job?.status === "done" && project.job.nothing_new.includes(chain.id) ? <p role="status" className="mb-3 text-sm text-warn">{NOTHING_NEW}</p> : null;
}

function More({ project, chain }: { project: ProjectView; chain: Chain }) {
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const run = useMutation({
    mutationFn: () => moreQuestions(project.id, chain.id, llmHeaders(useSettings.getState())),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["project", project.id] }); setAsking(false); },
  });
  if (!chain.more_allowed) return chain.questions.length > 0 ? <p className="text-sm text-muted">This chain has all the questions it can hold.</p> : null;
  if (!asking) return <button type="button" className="btn-secondary btn-sm" disabled={isWorking(project)} onClick={() => setAsking(true)}>Generate more</button>;
  return (
    <div className="rounded-xl border border-line-strong p-4">
      <p className="text-sm">{moreCost(project)}</p>
      {run.isError && <p role="alert" className="mt-2 text-sm text-bad">{run.error.message}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className="btn-secondary btn-sm" disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Starting…" : "Yes, generate more"}</button>
        <button type="button" className="btn-secondary btn-sm" disabled={run.isPending} onClick={() => setAsking(false)}>Cancel</button>
      </div>
    </div>
  );
}

function Status({ project }: { project: ProjectView }) {
  const qc = useQueryClient();
  const resume = useMutation({
    mutationFn: () => continueProject(project.id, llmHeaders(useSettings.getState())),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", project.id] }),
  });
  if (isWorking(project)) {
    const step = projectStep(project.job!.stage);
    return (
      <div role="status" className="card mt-6 p-5">
        <ol className="space-y-1 text-sm">
          {PROJECT_STEPS.map((s, i) => (
            <li key={s.id} className={i === step ? "text-white" : "text-muted"} aria-current={i === step ? "step" : undefined}>
              {i < step ? "✓ " : i === step ? "→ " : "· "}{s.label}{s.id === "writing" && i === step ? ` (${written(project)} of ${project.chains.length} chains)` : ""}
            </li>
          ))}
        </ol>
        <p className="mt-3 text-sm text-muted">This takes a few minutes. You may close the page and come back.</p>
      </div>
    );
  }
  const failed = project.job !== null && (project.job.status === "failed" || project.job.status === "needs_key");
  if (!failed && project.complete) return null;
  return (
    <div className="card mt-6 border-warn/50 p-5">
      <p role="alert" className="break-words">{project.job?.error ?? (nothingNewTitles(project).length ? `Nothing new was found for: ${nothingNewTitles(project).join(", ")}.` : "Some chains of questions are not written yet.")}</p>
      {resume.isError && <p role="alert" className="mt-2 text-sm text-bad">{resume.error.message}</p>}
      {!project.complete && (
        <button type="button" className="btn-secondary btn-sm mt-3" disabled={resume.isPending} onClick={() => resume.mutate()}>
          {resume.isPending ? "Starting…" : "Continue"}
        </button>
      )}
    </div>
  );
}

function Found({ project }: { project: ProjectView }) {
  if (project.files_read.length === 0) return null;
  const files = project.kind === "repo" ? `${project.files_read.length} files were read` : "Your answers were read";
  return (
    <div className="mt-6 space-y-3 text-sm text-muted">
      <p>
        {files}; {project.findings.length} things were found in them.
        {project.dropped_quotes > 0 && ` ${droppedLine(project.dropped_quotes)}`}
      </p>
      {project.secrets.length > 0 && (
        <div role="alert" className="rounded-lg border border-warn/50 bg-warn/10 p-3 text-white">
          <p>Lines that look like keys or passwords were removed before anything was sent or stored. If one is real, change it: it is public.</p>
          <ul className="mt-2 list-disc pl-5">{project.secrets.map((s) => <li key={`${s.file}:${s.line}`} className="break-all">{s.file}, line {s.line}</li>)}</ul>
        </div>
      )}
      <details>
        <summary className="cursor-pointer text-white">What was found</summary>
        <ul className="mt-3 space-y-3">
          {project.findings.map((f) => (
            <li key={f.id} className="rounded-xl border border-line p-3">
              <p className="break-words text-white">{f.name} <span className="text-muted">· {f.kind}</span></p>
              <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-black/30 p-2 text-xs">{f.quote}</pre>
              <p className="mt-1"><Source link={f.link} /></p>
              {f.reason_link && <p className="mt-2 break-words">Why, in the project&apos;s words: “{f.reason_quote}” <Source link={f.reason_link} /></p>}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

export function ProjectScreen({ id }: { id: string }) {
  const q = useQuery({
    queryKey: ["project", id], queryFn: () => getProject(id),
    refetchInterval: (query) => (query.state.data && isWorking(query.state.data) ? 2500 : false),
  });
  const [picked, setPicked] = useState<string | null>(null);        // null on a phone = the list of chains; a laptop shows the first one
  if (q.isPending) return <p role="status" className="text-muted">Loading the project…</p>;
  if (q.isError) return (
    <div role="alert" className="card p-5">
      <p>{q.error.message}</p>
      <Link href="/projects" className="btn-secondary btn-sm mt-3 inline-flex">All projects</Link>
    </div>
  );
  const project = q.data;
  const chain = project.chains.find((c) => c.id === picked) ?? project.chains[0];
  const repo = safeLink(project.repo_url);
  const any = written(project) > 0;
  return (
    <>
      <p className="text-sm"><Link href="/projects" className="text-muted underline">All projects</Link></p>
      <h1 className="mt-3 break-words text-[2rem] font-normal leading-[1.1] tracking-[-0.035em] sm:text-[2.6rem]">{project.name}</h1>
      <p className="mt-2 text-sm text-muted">
        {project.kind === "repo" ? <>Interview questions about {repo ? <a href={repo} target="_blank" rel="noopener noreferrer" className="underline">this repository</a> : "this repository"}{project.commit ? `, as it was at commit ${project.commit.slice(0, 7)}` : ""}.</> : "Interview questions about the project you described."}
        {" "}The answers are drafts written by a model: check them before you rely on them.
      </p>
      {project.my_part && <p className="mt-1 break-words text-sm text-muted">Your part: {project.my_part}</p>}
      <Status project={project} />
      <Found project={project} />

      {any && chain && (
        <div className="mt-8 lg:grid lg:grid-cols-[16rem_minmax(0,1fr)] lg:items-start lg:gap-6">
          <nav aria-label="Question chains" className={picked ? "hidden lg:block" : ""}>
            <ul className="space-y-2">
              {project.chains.map((c) => (
                <li key={c.id}>
                  <button type="button" onClick={() => setPicked(c.id)} aria-current={picked === c.id ? "true" : undefined}
                    className={`w-full rounded-xl border px-4 py-3 text-left text-sm ${c.id === chain.id ? "border-line lg:border-accent lg:bg-accent/15" : "border-line"}`}>
                    <span className="block font-medium">{c.title}</span>
                    <span className="block text-xs text-muted">{c.questions.length > 0 ? `${c.questions.length} questions` : project.job?.nothing_new.includes(c.id) ? "Nothing new found" : "Not written yet"}</span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <section aria-label={chain.title} className={picked ? "" : "hidden lg:block"}>
            <button type="button" className="mb-4 text-sm text-muted underline lg:hidden" onClick={() => setPicked(null)}>← Chains</button>
            <h2 className="text-xl font-normal tracking-[-0.025em]">{chain.title}</h2>
            <ul className="mt-3 space-y-3">
              {chain.questions.map((item) => <Question key={item.id} project={project} chain={chain.id} q={item} />)}
            </ul>
            <div className="mt-4"><NothingNew project={project} chain={chain} /><More key={chain.id} project={project} chain={chain} /></div>
          </section>
        </div>
      )}
    </>
  );
}
