/**
 * roadmaps/page.tsx - the "My roadmaps" screen: every roadmap of the current learner with its status and progress.
 */
import { MyRoadmaps } from "@/components/MyRoadmaps";
import { RequireAuth } from "@/components/RequireAuth";

export default function RoadmapsPage() {
  return (
    <section className="mx-auto max-w-5xl px-5 py-10">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">My roadmaps</h1>
      <p className="mt-2 text-muted">Everything you have planned, and how far you are in each one. Your ticks are saved on the server.</p>
      <div className="mt-8"><RequireAuth><MyRoadmaps /></RequireAuth></div>
    </section>
  );
}
