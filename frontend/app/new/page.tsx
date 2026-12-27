/**
 * new/page.tsx - the New roadmap screen. The form is a client component (NewEntry chooses which); Suspense is required because it reads the address (?job=...).
 */
import { Suspense } from "react";
import { NewEntry } from "@/components/NewEntry";
import { RequireAuth } from "@/components/RequireAuth";

export default function NewPage() {
  return (
    <section className="mx-auto max-w-2xl px-5 py-10">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">New roadmap</h1>
      <div className="mt-2"><RequireAuth><Suspense fallback={<p className="text-muted">Loading…</p>}><NewEntry /></Suspense></RequireAuth></div>
    </section>
  );
}
