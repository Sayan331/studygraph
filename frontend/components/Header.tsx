/**
 * Header.tsx - the top bar: product name and links to the screens (Settings, New roadmap, the sample roadmap).
 * Why: one navigation component for every screen; plain links, no client state.
 */
import Link from "next/link";

export const SAMPLE_ROADMAP_ID = "b03300fa-df93-4e8b-ae31-86a673012a23";

export function Header() {
  return (
    <header className="flex h-14 items-center gap-5 border-b border-line bg-panel px-5">
      <Link href="/" className="text-lg font-bold">StudyGraph</Link>
      <nav aria-label="Main" className="flex gap-1 text-sm">
        <Link className="rounded-full px-3 py-1.5 hover:bg-panel2" href="/new">New roadmap</Link>
        <Link className="rounded-full px-3 py-1.5 hover:bg-panel2" href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
        <Link className="rounded-full px-3 py-1.5 hover:bg-panel2" href="/settings">Settings</Link>
      </nav>
    </header>
  );
}
