import { ChevronLeft } from "lucide-react";
import Link from "next/link";

export function SamplesBack() {
  return (
    <Link href="/samples" className="inline-flex shrink-0 items-center gap-0.5 rounded-full py-1 pr-2 text-sm text-muted transition-colors hover:text-white">
      <ChevronLeft size={16} aria-hidden />
      <span className="sm:hidden">Samples</span><span className="hidden sm:inline">Sample roadmaps</span>
    </Link>
  );
}
