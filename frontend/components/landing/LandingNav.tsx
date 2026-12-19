/**
 * LandingNav.tsx - the landing page's top bar (template layout: logo left, links centred, white pill button right). On a phone the links
 * move into a small menu.
 */
import Link from "next/link";
import { SAMPLE_ROADMAP_ID } from "../Header";
import { UserMenu } from "../UserMenu";

const link = "rounded-full px-3 py-2 text-[15px] text-muted transition-colors hover:text-white";

export function LandingNav() {
  return (
    <header className="sticky top-0 z-40 bg-bg/75 backdrop-blur-md">
      <div className="mx-auto flex h-[72px] max-w-6xl items-center gap-2 px-5 sm:px-8">
        <Link href="/" className="text-xl font-medium tracking-[-0.04em]">StudyGraph</Link>
        <nav aria-label="Main" className="mx-auto hidden items-center gap-2 md:flex">
          <a className={link} href="#how">How it works</a>
          <a className={link} href="#hood">Under the hood</a>
          <Link className={link} href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
          <Link className={link} href="/roadmaps">My roadmaps</Link>
          <Link className={link} href="/settings">Settings</Link>
        </nav>
        <div className="ml-auto flex items-center gap-2 md:ml-0">
          <details className="relative md:hidden">
            <summary className="btn-secondary btn-sm cursor-pointer list-none">Menu</summary>
            <nav aria-label="Menu" className="card absolute right-0 mt-2 flex w-56 flex-col p-2">
              <a className={link} href="#how">How it works</a>
              <a className={link} href="#hood">Under the hood</a>
              <Link className={link} href={`/r/${SAMPLE_ROADMAP_ID}`}>Sample roadmap</Link>
              <Link className={link} href="/roadmaps">My roadmaps</Link>
              <Link className={link} href="/settings">Settings</Link>
              <Link className={link} href="/sign-in">Sign in</Link>
            </nav>
          </details>
          <UserMenu signInClass="hidden sm:inline-flex" />
          <Link href="/new" className="btn-primary btn-sm gap-0">Build<span className="hidden sm:inline">&nbsp;your roadmap</span></Link>
        </div>
      </div>
    </header>
  );
}
