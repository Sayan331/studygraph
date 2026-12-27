/**
 * Header.tsx - the top bar: product name, links to the screens (My roadmaps, New roadmap, the sample roadmap, Settings) and the account menu (Sign in / avatar).
 * Why: one navigation component for every screen; plain links, no client state. On a phone the Sample link is left out and Settings becomes a gear icon (the links plus the account control do not fit in 390 px; the landing page and the empty "My roadmaps" page both link to the sample).
 */
import { Settings } from "lucide-react";
import Link from "next/link";
import { UserMenu } from "./UserMenu";

export const SAMPLE_ROADMAP_ID = "95b3e170-6f94-41ab-bd98-c7fd4907548c";
/** The curated roadmap the home page offers once it is public. Only its address is here: the title, counts and content come from the API. */
export const CURATED_ROADMAP_ID = "4bad46a5-35ee-4914-88a3-0706ef011e47";

export function Header() {
  return (
    <header className="flex h-14 items-center gap-2 border-b-[0.8px] border-line bg-bg px-4 sm:gap-5 sm:px-6">
      <Link href="/" className="text-base font-medium tracking-[-0.03em] sm:text-lg">StudyGraph</Link>
      <nav aria-label="Main" className="flex gap-0.5 text-sm sm:gap-1">
        <Link className="rounded-full px-2.5 py-1.5 text-muted transition-colors hover:bg-white/5 hover:text-white sm:px-3" href="/roadmaps"><span className="sm:hidden">Roadmaps</span><span className="hidden sm:inline">My roadmaps</span></Link>
        <Link className="rounded-full px-2.5 py-1.5 text-muted transition-colors hover:bg-white/5 hover:text-white sm:px-3" href="/new">New<span className="hidden sm:inline"> roadmap</span></Link>
        <Link className="hidden rounded-full px-3 py-1.5 text-muted transition-colors hover:bg-white/5 hover:text-white sm:inline-block" href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
        <Link className="rounded-full px-2.5 py-1.5 text-muted transition-colors hover:bg-white/5 hover:text-white sm:px-3" href="/settings" aria-label="Settings"><Settings size={18} aria-hidden className="sm:hidden" /><span className="hidden sm:inline">Settings</span></Link>
      </nav>
      <div className="ml-auto"><UserMenu /></div>
    </header>
  );
}
