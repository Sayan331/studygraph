"use client";
/**
 * NewRoadmap.tsx - the two-step intake and the planning progress.
 * Step 1: the form. Submit asks the profiler for follow-up questions (POST /roadmaps/profile, nothing is stored).
 * Step 2 (only if there are questions): answer or skip. Then POST /roadmaps creates the roadmap and its job.
 * Step 3: progress (polled), then a link to the roadmap. The job id is kept in the address so a refresh keeps the progress screen.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { AccessLink } from "./AccessLink";
import { JobProgress } from "./JobProgress";
import { SAMPLE_ROADMAP_ID } from "./Header";
import { createRoadmap, getMe, getProfileQuestions } from "@/lib/api";
import { isNotInvited } from "@/lib/access";
import { EMPTY_FORM, toIntake, validate, type FormErrors, type IntakeForm } from "@/lib/intake";
import { PLAN_STEPS } from "@/lib/jobs";
import { goals } from "@/lib/schemas";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";
import { useHydrated } from "@/lib/useHydrated";

const input = "mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-base";
const GOAL_LABEL = { placement: "Campus placement", job_switch: "Switching jobs", curiosity: "Learning for curiosity" } as const;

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

export function NewRoadmap() {
  const hydrated = useHydrated();
  const router = useRouter();
  const qc = useQueryClient();
  const params = useSearchParams();
  const jobId = params.get("job"), roadmapId = params.get("roadmap");
  const [form, setForm] = useState<IntakeForm>(EMPTY_FORM);
  const [errors, setErrors] = useState<FormErrors>({});
  const [questions, setQuestions] = useState<string[] | null>(null);
  const [answers, setAnswers] = useState<string[]>([]);
  const [done, setDone] = useState(false);
  const keySet = useSettings((s) => Boolean(s.keys[s.provider]));
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, retry: false, staleTime: 60_000 });          // invite list; a failure just shows the form

  const start = useMutation({
    mutationFn: async (withAnswers: boolean) => {
      const headers = llmHeaders(useSettings.getState());
      const intake = toIntake(form, withAnswers && questions ? questions.map((q, i) => ({ question: q, answer: answers[i] ?? "" })) : []);
      return createRoadmap(intake, headers);
    },
    onSuccess: (r) => { void qc.invalidateQueries({ queryKey: ["roadmaps"] }); router.replace(`/new?job=${r.job_id}&roadmap=${r.roadmap_id}`); },
  });
  const ask = useMutation({
    mutationFn: async () => getProfileQuestions(toIntake(form), llmHeaders(useSettings.getState())),
    onSuccess: (qs) => { if (qs.length === 0) start.mutate(false); else { setQuestions(qs); setAnswers(qs.map(() => "")); } },
  });

  if (!jobId && isNotInvited(me.data)) {
    return (
      <div role="status" className="card p-6">
        <h2 className="text-xl font-medium tracking-[-0.03em]">StudyGraph is invite-only for now</h2>
        <p className="mt-2 text-muted">
          You are signed in{me.data?.email ? <> as <b className="text-white">{me.data.email}</b></> : null}, but this address is not on the invite list yet, so building a new roadmap is switched off.
          You can still explore the sample roadmap, and your own roadmaps and progress stay available. To be added, <AccessLink />.
        </p>
        <Link href={`/r/${SAMPLE_ROADMAP_ID}`} className="mt-4 inline-block btn-primary">Open the sample roadmap</Link>
      </div>
    );
  }

  if (jobId) {
    return (
      <div>
        <h2 className="text-2xl font-normal tracking-[-0.03em]">Building your roadmap</h2>
        <div className="mt-5">
          <JobProgress jobId={jobId} steps={PLAN_STEPS} onDone={() => setDone(true)} onRetry={(id) => router.replace(`/new?job=${id}&roadmap=${roadmapId}`)} />
        </div>
        {done && roadmapId && <Link href={`/r/${roadmapId}`} className="mt-6 inline-block btn-primary">Open your roadmap</Link>}
      </div>
    );
  }

  const error = ask.error ?? start.error;
  const busy = ask.isPending || start.isPending;
  // Once the learner has seen errors, re-check on every edit so a fixed field's message disappears at once.
  const set = (patch: Partial<IntakeForm>) => { const next = { ...form, ...patch }; setForm(next); if (Object.keys(errors).length) setErrors(validate(next)); };

  if (questions) {
    return (
      <form onSubmit={(e) => { e.preventDefault(); start.mutate(true); }} aria-label="Follow-up questions">
        <h2 className="text-2xl font-normal tracking-[-0.03em]">A few quick questions</h2>
        <p className="mt-1 text-sm text-muted">These help place your starting point. Answer what you can; you can skip any or all of them.</p>
        {questions.map((q, i) => (
          <Field key={q} id={`q${i}`} label={q}>
            <textarea id={`q${i}`} rows={2} maxLength={1000} className={input} value={answers[i] ?? ""} onChange={(e) => setAnswers((a) => a.map((x, j) => (j === i ? e.target.value : x)))} />
          </Field>
        ))}
        <div className="mt-6 flex flex-wrap gap-3">
          <button type="submit" disabled={busy} className="inline-flex items-center gap-2 btn-primary disabled:opacity-50">
            {busy && <Loader2 size={18} className="animate-spin" aria-hidden />} Build my roadmap</button>
          <button type="button" disabled={busy} onClick={() => start.mutate(false)} className="btn-secondary disabled:opacity-50">Skip the questions</button>
          <button type="button" disabled={busy} onClick={() => setQuestions(null)} className="rounded-full px-3 py-2.5 text-muted underline">Back</button>
        </div>
        {error && <p role="alert" className="mt-4 text-bad">{error.message}</p>}
      </form>
    );
  }

  return (
    <form noValidate aria-label="New roadmap" onSubmit={(e) => {
      e.preventDefault();
      const found = validate(form);
      setErrors(found);
      if (Object.keys(found).length === 0) ask.mutate();
    }}>
      {hydrated && !keySet && (
        <p role="alert" className="rounded-lg border border-warn/50 bg-warn/10 p-3 text-sm">You have not set an API key yet. <Link href="/settings" className="underline">Open Settings</Link> to add one (Gemini has a free option).</p>
      )}
      <Field id="topics" label="What do you want to learn?" hint="Separate several topics with commas, e.g. RAG, vector databases" error={errors.topics}>
        <input id="topics" className={input} value={form.topics} onChange={(e) => set({ topics: e.target.value })} aria-invalid={!!errors.topics} aria-describedby={errors.topics ? "topics-err" : "topics-hint"} />
      </Field>
      <Field id="goal" label="What is it for?">
        <select id="goal" className={input} value={form.goal} onChange={(e) => set({ goal: e.target.value as IntakeForm["goal"] })}>
          {goals.map((g) => <option key={g} value={g}>{GOAL_LABEL[g]}</option>)}
        </select>
      </Field>
      <Field id="role" label="Target role (optional)" hint="e.g. ML engineer, backend developer"><input id="role" className={input} value={form.targetRole} maxLength={100} onChange={(e) => set({ targetRole: e.target.value })} /></Field>
      <Field id="background" label="Your background (optional)" hint="Education and experience in your own words" error={errors.background}>
        <textarea id="background" rows={3} className={input} value={form.background} onChange={(e) => set({ background: e.target.value })} />
      </Field>
      <div className="grid gap-x-4 sm:grid-cols-2">
        <Field id="hours" label="Hours per week" error={errors.weeklyHours}><input id="hours" inputMode="numeric" className={input} value={form.weeklyHours} onChange={(e) => set({ weeklyHours: e.target.value })} /></Field>
        <Field id="days" label="Days until your goal (optional)" error={errors.deadlineDays}><input id="days" inputMode="numeric" className={input} value={form.deadlineDays} onChange={(e) => set({ deadlineDays: e.target.value })} /></Field>
      </div>
      <Field id="channels" label="Favourite YouTube channels (optional)" hint="Names or @handles, separated by commas" error={errors.channels}><input id="channels" className={input} value={form.channels} onChange={(e) => set({ channels: e.target.value })} /></Field>
      <Field id="known" label="Topics you already know (optional)" error={errors.known}><input id="known" className={input} value={form.known} onChange={(e) => set({ known: e.target.value })} /></Field>
      <button type="submit" disabled={busy || (hydrated && !keySet)} className="mt-6 inline-flex items-center gap-2 btn-primary disabled:opacity-40">
        {busy && <Loader2 size={18} className="animate-spin" aria-hidden />} Continue</button>
      {error && <p role="alert" className="mt-4 text-bad">{error instanceof MissingKeyError ? "Add your API key in Settings first." : error.message}</p>}
    </form>
  );
}
