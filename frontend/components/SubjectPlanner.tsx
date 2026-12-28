"use client";
/**
 * SubjectPlanner.tsx - "New roadmap" with the subject form switched on: the form, then the subjects found, then they are built into one roadmap.
 * Why: the learner says what they are preparing for; the server finds the subjects, each with its reason; they are first shown as a plain list
 * with one question. Tick boxes and "Add a subject" appear only for "Only some subjects". The learner chooses, says who writes the notes of the
 * subjects that are not prepared, and only then is anything built. What was typed and found is kept in this tab (sessionStorage), so a refresh does not ask the model again.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { InviteOnly } from "./InviteOnly";
import { isNotInvited } from "@/lib/access";
import { buildSubjects, findSubjects, getMe, listProjects, matchSubject } from "@/lib/api";
import { useHealth } from "@/lib/health";
import { goals } from "@/lib/schemas";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";
import {
  chosenRows, day, EMPTY_SUBJECT_FORM, leftOutLines, nothingFoundLine, preparedFor, reasonLine, subjectFormErrors, toRow, totalLine,
  type FoundSubjects, type Level, type Row, type Scope, type SubjectForm, type SubjectFormErrors, type Writer,
} from "@/lib/subjects";

const input = "mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-base";
const GOAL_LABEL = { placement: "Campus placement", job_switch: "Switching jobs", curiosity: "Learning for curiosity" } as const;
const LEVELS: [Level | "", string][] = [["", "Level: not said"], ["none", "Not studied yet"], ["beginner", "Beginner"], ["intermediate", "Intermediate"], ["advanced", "Advanced"]];
const STORE = "studygraph.subjects.v1";

type Saved = { form: SubjectForm; found: FoundSubjects | null; rows: Row[]; scope: Scope | null; writer: Writer };
const EMPTY: Saved = { form: EMPTY_SUBJECT_FORM, found: null, rows: [], scope: null, writer: "studygraph" };
const WRITERS: [Writer, string][] = [["studygraph", "StudyGraph, with your API key"], ["chat", "Your own ChatGPT or Claude chat"]];

function load(): Saved {
  try {
    return { ...EMPTY, ...(JSON.parse(sessionStorage.getItem(STORE) ?? "{}") as Partial<Saved>) };
  } catch {
    return EMPTY;
  }
}

function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: React.ReactNode }) {
  return (
    <div className="mt-4">
      <label htmlFor={id} className="block text-sm font-medium">{label}</label>
      {children}
      {hint && !error && <p id={`${id}-hint`} className="mt-1 text-xs text-muted">{hint}</p>}
      {error && <p id={`${id}-err`} role="alert" className="mt-1 text-sm text-bad">{error}</p>}
    </div>
  );
}

const failure = (error: Error) => (error instanceof MissingKeyError ? "Add your API key in Settings first." : error.message);

export function SubjectPlanner() {
  const router = useRouter();
  const qc = useQueryClient();
  const [saved, setSaved] = useState<Saved>(load);                        // only rendered in the browser, after sign-in is known
  const [errors, setErrors] = useState<SubjectFormErrors>({});
  const [adding, setAdding] = useState("");
  const [notice, setNotice] = useState("");
  const keySet = useSettings((s) => Boolean(s.keys[s.provider]));
  const projectsOn = useHealth().data?.projects === true;
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, retry: false, staleTime: 60_000 });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => listProjects(), enabled: projectsOn });
  useEffect(() => { void useSettings.persist.rehydrate(); }, []);
  useEffect(() => { sessionStorage.setItem(STORE, JSON.stringify(saved)); }, [saved]);

  const { form, found, rows, scope, writer } = saved;
  const change = (patch: Partial<Saved>) => setSaved((s) => ({ ...s, ...patch }));
  const setForm = (patch: Partial<SubjectForm>) => {
    const next = { ...form, ...patch };
    change({ form: next });
    if (Object.keys(errors).length) setErrors(subjectFormErrors(next, today()));
  };
  const setRow = (name: string, patch: Partial<Row>) => change({ rows: rows.map((r) => (r.name === name ? { ...r, ...patch } : r)) });
  const headers = () => (keySet ? llmHeaders(useSettings.getState()) : {});      // the server says when a key is needed

  const find = useMutation({
    mutationFn: () => findSubjects(form, headers()),
    // nothing of their own was found: the learner adds by hand, so what they typed is ticked and the add box is open
    onSuccess: (f) => change({ found: f, rows: f.subjects.map((x) => ({ ...toRow(x), ticked: f.nothing_found })), scope: f.nothing_found ? "some" : null }),
  });
  const planned = chosenRows(rows, scope).some((r) => !preparedFor(r));          // prepared subjects alone need no writer
  const byChat = planned && writer === "chat";
  const add = useMutation({
    mutationFn: () => matchSubject(adding.trim(), rows.map((r) => r.name)),
    onSuccess: (m) => {
      if (m.duplicate_of) setNotice(`Already on the list as ${m.duplicate_of}.`);
      else if (m.subject) { setNotice(""); change({ rows: [...rows, { ...toRow(m.subject), ticked: true }], scope: scope ?? "some" }); }
      setAdding("");
    },
  });
  const build = useMutation({
    mutationFn: () => buildSubjects(form, {
      scope: scope!, ...(byChat ? { writer: "chat" as const } : {}),
      subjects: rows.map((r) => ({ name: r.name, reason_from: r.reason_from, quote: r.quote, project: r.project, usual_for: r.usual_for, level: r.level,
        ticked: scope === "complete" || r.ticked, use_core: r.core.kind === "unsure" ? r.useCore : null })),
    }, headers()),
    onSuccess: (r) => {
      sessionStorage.removeItem(STORE);
      void qc.invalidateQueries({ queryKey: ["roadmaps"] });
      router.replace(r.stages > 1 || byChat ? `/c/${r.roadmap_id}` : `/r/${r.roadmap_id}`);       // both show the build's progress and what is ready
    },
  });

  if (isNotInvited(me.data)) return <InviteOnly email={me.data?.email} />;

  const noKey = !keySet && <p className="mt-4 rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm">You have not set an API key yet. <Link href="/settings" className="underline">Open Settings</Link> to add one (Gemini has a free option).</p>;

  if (!found) {
    return (
      <form noValidate aria-label="New roadmap" onSubmit={(e) => {
        e.preventDefault();
        const problems = subjectFormErrors(form, today());
        setErrors(problems);
        if (Object.keys(problems).length === 0) find.mutate();
      }}>
        {noKey}
        <p className="mt-4 text-sm text-muted">Fill in what you like; one box is enough. StudyGraph reads it and lists the subjects to study, and you choose.</p>
        <Field id="goal" label="What is it for?">
          <select id="goal" className={input} value={form.goal} onChange={(e) => setForm({ goal: e.target.value as SubjectForm["goal"] })}>
            {goals.map((g) => <option key={g} value={g}>{GOAL_LABEL[g]}</option>)}
          </select>
        </Field>
        <Field id="inwords" label="In your own words" hint="e.g. I want a backend developer job and I am weak at databases">
          <textarea id="inwords" rows={2} maxLength={600} className={input} value={form.inWords} onChange={(e) => setForm({ inWords: e.target.value })} />
        </Field>
        <Field id="role" label="Target role (optional)"><input id="role" maxLength={100} className={input} value={form.targetRole} onChange={(e) => setForm({ targetRole: e.target.value })} /></Field>
        <Field id="job" label="Job description (optional)" hint="Paste the part about the work and the skills. Contact details and links are removed before anything is sent.">
          <textarea id="job" rows={4} maxLength={6000} className={input} value={form.jobDescription} onChange={(e) => setForm({ jobDescription: e.target.value })} />
        </Field>
        <Field id="wanted" label="Subjects you already want (optional)" hint="Separated by commas, e.g. SQL, Operating Systems" error={errors.wanted}>
          <input id="wanted" className={input} value={form.wanted} onChange={(e) => setForm({ wanted: e.target.value })} />
        </Field>
        <Field id="background" label="Your background (optional)" hint="What you have studied or built, in your own words">
          <textarea id="background" rows={2} maxLength={1000} className={input} value={form.background} onChange={(e) => setForm({ background: e.target.value })} />
        </Field>
        <Field id="known" label="Topics you already know (optional)" error={errors.known}><input id="known" className={input} value={form.known} onChange={(e) => setForm({ known: e.target.value })} /></Field>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Field id="hours" label="Hours per week" error={errors.weeklyHours}><input id="hours" inputMode="numeric" className={input} value={form.weeklyHours} onChange={(e) => setForm({ weeklyHours: e.target.value })} /></Field>
          <Field id="date" label="Date of your goal (optional)" error={errors.date}><input id="date" type="date" className={input} value={form.date} onChange={(e) => setForm({ date: e.target.value })} /></Field>
        </div>
        {projectsOn && (projects.data?.projects.length ?? 0) > 0 && (
          <fieldset className="mt-4">
            <legend className="text-sm font-medium">Use your projects (optional)</legend>
            {projects.data!.projects.map((p) => (
              <label key={p.id} className="mt-2 flex items-center gap-2 text-sm">
                <input type="checkbox" checked={form.projectIds.includes(p.id)} onChange={(e) => setForm({ projectIds: e.target.checked ? [...form.projectIds, p.id].slice(0, 5) : form.projectIds.filter((i) => i !== p.id) })} />{p.name}
              </label>
            ))}
          </fieldset>
        )}
        <p className="mt-4 text-xs text-muted">What you type goes to your model provider with your key. Do not paste private or confidential text.</p>
        {errors.nothing && <p role="alert" className="mt-3 text-sm text-bad">{errors.nothing}</p>}
        <button type="submit" disabled={find.isPending} className="mt-4 inline-flex items-center gap-2 btn-primary disabled:opacity-40">
          {find.isPending && <Loader2 size={18} className="animate-spin" aria-hidden />} Find my subjects</button>
        {find.isError && <p role="alert" className="mt-4 text-bad">{failure(find.error)}</p>}
      </form>
    );
  }

  const back = () => change({ found: null, rows: [], scope: null });
  const chosen = chosenRows(rows, scope);
  const needsKey = found.personal || chosen.some((r) => !preparedFor(r));
  return (
    <div>
      <h2 className="text-2xl font-normal tracking-[-0.03em]">What you need</h2>
      {leftOutLines(found).map((line) => <p key={line} className="mt-2 text-sm text-muted">{line}</p>)}
      {(found.nothing_found || rows.length === 0) && <p role="status" className="mt-3 text-sm">{nothingFoundLine(rows.length > 0)}</p>}
      {rows.length > 0 && (
        <>
          <fieldset className="mt-4">
            <legend className="text-sm font-medium">What should the roadmap cover?</legend>
            <div className="mt-2 flex flex-wrap gap-x-6 gap-y-2 text-sm">
              <label className="flex items-center gap-2"><input type="radio" name="scope" checked={scope === "complete"} onChange={() => change({ scope: "complete" })} />Complete roadmap</label>
              <label className="flex items-center gap-2"><input type="radio" name="scope" checked={scope === "some"} onChange={() => change({ scope: "some" })} />Only some subjects</label>
            </div>
          </fieldset>
          <p className="mt-2 text-sm text-muted">Each subject becomes a stage of one roadmap. Prepared subjects open at once; the others are planned one after another.</p>
        </>
      )}
      <ul className="mt-4 space-y-3">
        {rows.map((r) => {
          const core = preparedFor(r);
          return (
            <li key={r.name} className="rounded-2xl border border-line bg-panel p-4">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                {scope === "some" ? (
                  <label className="flex min-w-0 flex-1 basis-44 items-center gap-3 font-medium">
                    <input type="checkbox" className="size-5 shrink-0" checked={r.ticked} onChange={(e) => setRow(r.name, { ticked: e.target.checked })} />
                    <span className="break-words">{r.name}</span>
                  </label>
                ) : <span className="min-w-0 flex-1 basis-44 break-words font-medium">{r.name}</span>}
                <select aria-label={`Your level in ${r.name}`} className="rounded-lg border border-line bg-panel2 px-2 py-1.5 text-sm" value={r.level ?? ""} onChange={(e) => setRow(r.name, { level: (e.target.value || null) as Level | null })}>
                  {LEVELS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </div>
              <p className="mt-2 break-words text-sm text-muted">{reasonLine(r)}</p>
              {core && (
                <p className="mt-2 text-sm"><span className="rounded-full border border-ok/60 px-2 py-0.5 text-xs">Prepared</span> {core.title} · version {core.version} · {day(core.published_on)}
                  <span className="mt-1 block text-xs text-muted">Covers: {core.covers} Not covered: {core.not_covered}</span></p>
              )}
              {r.core.kind === "unsure" && r.core.options.map((o) => (
                <fieldset key={o.subject} className="mt-2 text-sm">
                  <legend>There is a prepared subject called <b>{o.title}</b>. Is it the one you mean?</legend>
                  <p className="text-xs text-muted">Covers: {o.covers} Not covered: {o.not_covered}</p>
                  <label className="mt-1 flex items-center gap-2"><input type="radio" name={`core-${r.name}`} checked={r.useCore === o.subject} onChange={() => setRow(r.name, { useCore: o.subject })} />Use the prepared subject {o.title}</label>
                  <label className="mt-1 flex items-center gap-2"><input type="radio" name={`core-${r.name}`} checked={r.useCore === null} onChange={() => setRow(r.name, { useCore: null })} />Plan it separately</label>
                </fieldset>
              ))}
            </li>
          );
        })}
      </ul>

      {(scope === "some" || rows.length === 0) && (
        <form className="mt-4" onSubmit={(e) => { e.preventDefault(); if (adding.trim()) add.mutate(); }}>
          <label htmlFor="add" className="block text-sm font-medium">Add a subject</label>
          <div className="mt-1 flex gap-2">
            <input id="add" maxLength={60} className="w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-base" value={adding} onChange={(e) => { setAdding(e.target.value); setNotice(""); }} />
            <button type="submit" disabled={add.isPending || !adding.trim()} className="btn-secondary btn-sm shrink-0 disabled:opacity-40">Add</button>
          </div>
          {notice && <p role="status" className="mt-1 text-sm text-muted">{notice}</p>}
          {add.isError && <p role="alert" className="mt-1 text-sm text-bad">{failure(add.error)}</p>}
        </form>
      )}

      {projectsOn && <p className="mt-4 rounded-2xl border border-line p-4 text-sm"><Link href="/projects" className="underline hover:text-white">Interview questions about your projects</Link></p>}

      {rows.length === 0 ? <button type="button" onClick={back} className="mt-6 btn-secondary">Back to the form</button> : (
      <div className="mt-6 rounded-2xl bg-panel2 p-4" data-testid="build-line">
        {chosen.length > 0 && scope ? (
          <p className="text-sm">{totalLine(chosen, found)}</p>
        ) : (
          <p className="text-sm text-muted">{scope === null ? "Say first whether you want the complete roadmap or only some subjects." : "Tick the subjects you want."}</p>
        )}
        {chosen.length > 0 && needsKey && noKey}
        {planned && (
          <fieldset className="mt-3">
            <legend className="text-sm font-medium">Who writes the notes and finds the videos?</legend>
            <div className="mt-1 space-y-1.5 text-sm">
              {WRITERS.map(([value, label]) => <label key={value} className="flex items-start gap-2"><input type="radio" name="writer" className="mt-1" checked={writer === value} onChange={() => change({ writer: value })} />{label}</label>)}
            </div>
            {writer === "chat" && <p className="mt-1.5 text-xs text-muted">Your key is used to list the topics. Then you copy a prompt into your chat and paste the answer back, at most 8 topics at a time. The next screens show how many parts there are.</p>}
          </fieldset>
        )}
        <div className="mt-3 flex flex-wrap gap-3">
          <button type="button" disabled={!scope || chosen.length === 0 || build.isPending} onClick={() => build.mutate()} className="inline-flex items-center gap-2 btn-primary disabled:opacity-40">
            {build.isPending && <Loader2 size={18} className="animate-spin" aria-hidden />}{chosen.length === 1 ? `Build ${chosen[0]!.name}` : "Build my roadmap"}</button>
          <button type="button" onClick={back} className="rounded-full px-3 py-2.5 text-muted underline">Back to the form</button>
        </div>
        {build.isError && <p role="alert" className="mt-3 text-sm text-bad">{failure(build.error)}</p>}
      </div>
      )}
    </div>
  );
}

function today(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}
