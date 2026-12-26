/**
 * c/[id]/page.tsx - a curated roadmap: stages, modules and concepts. Where you are inside it is in the query (?stage=..&module=..).
 */
import { Suspense } from "react";
import { CuratedScreen } from "@/components/curated/CuratedScreen";

export default async function CuratedPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <Suspense fallback={null}><CuratedScreen id={id} /></Suspense>;
}
