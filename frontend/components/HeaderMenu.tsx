"use client";
/**
 * HeaderMenu.tsx - the phone's menu in the app's top bar: the links that do not fit beside the others.
 * Why: at 360 px there is no room for "Sample roadmaps" and Settings next to the rest. The bar stays on screen while pages change, so the menu
 * closes itself after a choice, on a click elsewhere and on Escape. It is its own component because Header.tsx also exports constants that pages
 * rendered on the server import.
 */
import { Menu } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";

const link = "rounded-full px-3 py-2 text-[15px] text-muted transition-colors hover:bg-white/5 hover:text-white";

export function HeaderMenu() {
  const menu = useRef<HTMLDetailsElement>(null);
  const close = () => { if (menu.current) menu.current.open = false; };
  useEffect(() => {
    const away = (e: MouseEvent | KeyboardEvent) => {
      if (!menu.current?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !menu.current.contains(e.target as Node)) menu.current.open = false;
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", away);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", away); };
  }, []);
  return (
    <details ref={menu} className="relative sm:hidden">
      <summary aria-label="Menu" className="cursor-pointer list-none rounded-full px-1 py-1.5 text-muted transition-colors hover:bg-white/5 hover:text-white"><Menu size={18} aria-hidden className="my-px" /></summary>
      {/* anchored to the screen, not to the button: the button sits mid-bar, and a box hanging from it would leave a small screen */}
      <div className="card fixed right-3 top-12 z-50 flex w-52 flex-col p-2">
        <Link className={link} href="/samples" onClick={close}>Sample roadmaps</Link>
        <Link className={link} href="/settings" onClick={close}>Settings</Link>
      </div>
    </details>
  );
}
