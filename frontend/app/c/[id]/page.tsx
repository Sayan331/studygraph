import { Suspense } from "react";
import { CuratedScreen } from "@/components/curated/CuratedScreen";

export default async function CuratedPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <Suspense fallback={null}><CuratedScreen id={id} /></Suspense>;
}
