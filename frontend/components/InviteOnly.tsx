/**
 * InviteOnly.tsx - what a signed-in learner who is not on the invite list sees instead of a "New roadmap" form.
 * Why: both forms (the old one and the subject form) say the same thing.
 */
import Link from "next/link";
import { AccessLink } from "./AccessLink";

export function InviteOnly({ email }: { email: string | null | undefined }) {
  return (
    <div role="status" className="card p-6">
      <h2 className="text-xl font-medium tracking-[-0.03em]">StudyGraph is invite-only for now</h2>
      <p className="mt-2 text-muted">
        You are signed in{email ? <> as <b className="text-white">{email}</b></> : null}, but this address is not on the invite list yet, so building a new roadmap is switched off.
        You can still explore the sample roadmaps, and your own roadmaps and progress stay available. To be added, <AccessLink />.
      </p>
      <Link href="/samples" className="mt-4 inline-block btn-primary">See the sample roadmaps</Link>
    </div>
  );
}
