"use client";
/**
 * UserMenu.tsx - the top-right account control: "Sign in" when signed out, otherwise the learner's avatar (GitHub picture or initials) with a menu
 * showing who they are and a Sign out button.
 * Sign-out REMOVES the saved LLM key from this browser by default: the next person on a shared computer must not be able to spend
 * it. The checkbox "Keep my API key on this device" opts out. Cached roadmap data is cleared too, so nothing private stays on screen or in memory.
 */
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { initials, signInPath } from "@/lib/auth";
import { signOut, useAuth } from "@/lib/authStore";
import { useSettings } from "@/lib/settings";

/** "Sign in" inside the home page's phone menu: only for someone signed out. Signed in, the account picture beside the menu is shown, as on a laptop. */
export function MenuSignIn({ className }: { className: string }) {
  const signedOut = useAuth((s) => s.status === "signedOut");
  return signedOut ? <Link className={className} href="/sign-in">Sign in</Link> : null;
}

export function UserMenu({ signInClass = "" }: { signInClass?: string }) {
  const { status, user } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const qc = useQueryClient();
  const menu = useRef<HTMLDetailsElement>(null);
  const [keepKey, setKeepKey] = useState(false);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (!menu.current?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !menu.current.contains(e.target as Node)) menu.current.open = false;
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); };
  }, []);

  if (status === "loading") return <span aria-hidden className="inline-block size-9" />;           // same size as the avatar: no jump when it appears
  if (status === "signedOut" || !user) return <Link href={pathname === "/" ? "/sign-in" : signInPath(pathname)} className={`btn-secondary btn-sm shrink-0 whitespace-nowrap !px-3 sm:!px-[17px] ${signInClass}`}>Sign in</Link>;

  async function leave() {
    setLeaving(true);
    await signOut();
    if (!keepKey) useSettings.getState().clearAllKeys();
    qc.clear();
    router.replace("/");
  }

  return (
    <details ref={menu} className="relative">
      <summary aria-label={`Account menu for ${user.name}`} className="grid size-9 cursor-pointer list-none place-items-center overflow-hidden rounded-full border-[0.8px] border-line-strong bg-panel2 text-sm font-medium">
        {user.avatar
          // eslint-disable-next-line @next/next/no-img-element -- a tiny remote GitHub picture; next/image would need the host configured for nothing
          ? <img src={user.avatar} alt="" width={36} height={36} className="size-full object-cover" referrerPolicy="no-referrer" />
          : <span aria-hidden>{initials(user.name)}</span>}
      </summary>
      <div role="menu" aria-label="Account" className="card absolute right-0 z-50 mt-2 w-72 p-4 text-sm">
        <p className="truncate font-medium" data-testid="user-name">{user.name}</p>
        {user.email && <p className="truncate text-xs text-muted">{user.email}</p>}
        <label className="mt-4 flex cursor-pointer items-start gap-2 text-xs text-muted">
          <input type="checkbox" checked={keepKey} onChange={(e) => setKeepKey(e.target.checked)} className="mt-0.5 accent-[#6B4CEB]" />
          <span>Keep my API key on this device<br /><span className="opacity-80">Off by default, so the next person on this computer cannot use your key.</span></span>
        </label>
        <button type="button" onClick={leave} disabled={leaving} className="btn-secondary btn-sm mt-4 w-full">{leaving ? "Signing out…" : "Sign out"}</button>
      </div>
    </details>
  );
}
