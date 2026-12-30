import { PackScreen } from "@/components/PackScreen";

export default async function PackPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PackScreen id={id} />;
}
