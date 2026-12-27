/**
 * c/[id]/pack/page.tsx - the prompt pack of one roadmap: write its notes with your own chat, part by part.
 */
import { PackScreen } from "@/components/PackScreen";

export default async function PackPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PackScreen id={id} />;
}
