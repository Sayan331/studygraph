/**
 * LandingNav.tsx - the landing page's top bar: logo, in-page links, links to the app, and the main button. On a phone the links sit in a menu.
 */
import Link from "next/link";
import { SAMPLE_ROADMAP_ID } from "../Header";

const link = "rounded-full px-3 py-1.5 text-sm text-[#c9d4ff] hover:bg-white/10 hover:text-white";

export function LandingNav() {
  return (
    <header className="sticky top-0 z-40 border-b border-white/10 bg-[#0a0f1f]/80 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-6xl items-center gap-2 px-4 sm:px-6">
        <Link href="/" className="mr-2 text-lg font-bold">StudyGraph</Link>
        <nav aria-label="Main" className="hidden items-center gap-1 md:flex">
          <a className={link} href="#how">How it works</a>
          <a className={link} href="#hood">Under the hood</a>
          <Link className={link} href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
          <Link className={link} href="/settings">Settings</Link>
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <details className="relative md:hidden">
            <summary className="cursor-pointer list-none rounded-full border border-white/15 px-3 py-1.5 text-sm">Menu</summary>
            <nav aria-label="Menu" className="absolute right-0 mt-2 flex w-56 flex-col rounded-2xl border border-white/10 bg-[#0d1430] p-2 shadow-xl">
              <a className={link} href="#how">How it works</a>
              <a className={link} href="#hood">Under the hood</a>
              <Link className={link} href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
              <Link className={link} href="/settings">Settings</Link>
            </nav>
          </details>
          <Link href="/new" className="rounded-full bg-accent px-4 py-1.5 text-sm font-semibold text-black hover:brightness-110">Build<span className="hidden sm:inline"> your roadmap</span></Link>
        </div>
      </div>
    </header>
  );
}
