/**
 * settings/data/page.tsx - the "My data" screen: what is stored for the signed-in learner, and deleting it.
 */
import { MyData } from "@/components/MyData";
import { RequireAuth } from "@/components/RequireAuth";

export default function MyDataPage() {
  return (
    <section className="mx-auto max-w-2xl px-5 py-10">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">My data</h1>
      <p className="mt-2 text-muted">What StudyGraph stores on its server for you, roadmap by roadmap, and how to delete it.</p>
      <div className="mt-8"><RequireAuth><MyData /></RequireAuth></div>
    </section>
  );
}
