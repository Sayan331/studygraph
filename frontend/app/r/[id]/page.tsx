/**
 * r/[id]/page.tsx - the roadmap screen for one roadmap id (Graph and Path tabs).
 */
import { RoadmapScreen } from "@/components/RoadmapScreen";

export default async function RoadmapPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <RoadmapScreen id={id} />;
}
