/**
 * projects/[id]/page.tsx - one project and its question chains.
 */
import { ProjectScreen } from "@/components/ProjectScreen";
import { RequireAuth } from "@/components/RequireAuth";

export default async function ProjectPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <section className="mx-auto max-w-5xl px-5 py-10">
      <RequireAuth><ProjectScreen id={id} /></RequireAuth>
    </section>
  );
}
