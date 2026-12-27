/**
 * samples/page.tsx - "Sample roadmaps": choose one of the public roadmaps. Open to everybody, signed in or not.
 */
import type { Metadata } from "next";
import { SampleChoice } from "@/components/SampleChoice";

export const metadata: Metadata = { title: "Sample roadmaps · StudyGraph" };

export default function SamplesPage() {
  return (
    <section className="mx-auto max-w-4xl px-5 py-10 sm:py-14">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">Sample roadmaps</h1>
      <p className="mt-2 text-muted">Open one and look around. No account needed to read.</p>
      <div className="mt-8"><SampleChoice /></div>
    </section>
  );
}
