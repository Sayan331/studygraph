"use client";
/**
 * StageNote.tsx - the lines above one subject of a roadmap built from the subject form: is it planned, are its notes written, what was left out.
 * Why: a subject's notes are written when it is first opened, not when the roadmap is made, so that nothing is spent on subjects never looked at.
 * The writing starts by itself once; after a failure the learner presses the button, so a broken key is not tried again and again.
 * When the learner's own chat writes the notes, nothing is started: the line leads to the prompt pack.
 */
import { useMutation } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";
import { writeStageNotes } from "@/lib/api";
import type { CuratedStage } from "@/lib/curated";
import { llmHeaders, MissingKeyError, useSettings } from "@/lib/settings";
import { fromChat, STATE_WORDS, type SubjectPlan } from "@/lib/subjects";

type Props = { roadmapId: string; stage: CuratedStage; plan: SubjectPlan | null; onStarted: () => void };

const asked = new Set<string>();          // the stages whose notes were asked for by themselves since the page was loaded

export function StageNote({ roadmapId, stage, plan, onStarted }: Props) {
  const subject = plan?.subjects.find((s) => s.stage === stage.id);
  const writing = !!plan?.writing[stage.id];
  const keySet = useSettings((s) => Boolean(s.keys[s.provider]));
  const write = useMutation({ mutationFn: () => writeStageNotes(roadmapId, stage.id, llmHeaders(useSettings.getState())), onSuccess: onStarted });
  const chat = fromChat(plan, stage.id);
  const unwritten = stage.state === "ready" && stage.unwritten > 0 && !!plan && !writing;
  const missing = unwritten && !chat;
  const key = `${roadmapId}/${stage.id}`;
  const { mutate } = write;

  useEffect(() => { void useSettings.persist.rehydrate(); }, []);
  useEffect(() => {
    if (!missing || !keySet || stage.notes_error || asked.has(key)) return;
    asked.add(key);
    mutate();
  }, [missing, keySet, stage.notes_error, key, mutate]);

  const shared = subject?.shared ?? [];
  const error = write.error;
  if (stage.state === "ready" && !writing && !missing && !chat && !subject?.basic && shared.length === 0) return null;
  return (
    <div className="max-h-[30dvh] shrink-0 overflow-y-auto border-b border-line bg-panel2 px-4 py-2 text-sm" data-testid="stage-note">
      {stage.state !== "ready" && <p role="status">{STATE_WORDS[stage.state]}.{subject?.error && <span className="text-muted"> {subject.error}</span>}</p>}
      {subject?.basic && <p className="text-muted">Planned by the light model: treat this subject as basic.</p>}
      {writing && <p role="status" className="flex items-center gap-2"><Loader2 size={16} className="shrink-0 animate-spin" aria-hidden />Writing the notes of this subject. The topics can be read already.</p>}
      {chat && stage.state === "ready" && (
        <p>Your own chat writes this subject&apos;s notes{stage.unwritten > 0 ? `: ${stage.unwritten === 1 ? "1 topic has" : `${stage.unwritten} topics have`} none yet` : ""}. <Link href={`/c/${roadmapId}/pack`} className="underline">Open the prompt pack</Link></p>
      )}
      {missing && (
        <div>
          <p role={stage.notes_error ? "alert" : undefined}>{stage.unwritten === 1 ? "1 topic has" : `${stage.unwritten} topics have`} no notes yet.{stage.notes_error && <span className="text-muted"> {stage.notes_error}</span>}</p>
          {!keySet ? <p className="mt-1 text-muted">Add your API key in <Link href="/settings" className="underline">Settings</Link> to have them written.</p>
            : <button type="button" onClick={() => mutate()} disabled={write.isPending} className="btn-secondary btn-sm mt-1.5 disabled:opacity-50">Write the notes</button>}
          {error && <p role="alert" className="mt-1 text-bad">{error instanceof MissingKeyError ? "Add your API key in Settings first." : error.message}</p>}
        </div>
      )}
      {shared.length > 0 && (
        <details className="mt-1">
          <summary className="cursor-pointer text-muted underline">{shared.length === 1 ? "1 topic is" : `${shared.length} topics are`} taught in an earlier subject</summary>
          <ul className="mt-1 space-y-0.5 text-muted">{shared.map((s) => <li key={s.title} className="break-words">{s.title}: see {s.with_title}{s.stage && ` in ${s.stage}`}</li>)}</ul>
        </details>
      )}
    </div>
  );
}
