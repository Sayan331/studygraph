/**
 * projects/page.tsx - the "Projects" screen: the learner's projects and adding one.
 */
import { Projects } from "@/components/Projects";
import { RequireAuth } from "@/components/RequireAuth";

export default function ProjectsPage() {
  return (
    <section className="mx-auto max-w-2xl px-5 py-10">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">Projects</h1>
      <p className="mt-2 text-muted">Interview questions about your own work, with answers that only claim what your project shows.</p>
      <div className="mt-8"><RequireAuth><Projects /></RequireAuth></div>
    </section>
  );
}
