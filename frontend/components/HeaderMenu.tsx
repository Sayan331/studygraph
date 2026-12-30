"use client";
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
      {/* Keep the menu fixed to the screen so a narrow header does not clip it. */}
      <div className="card fixed right-3 top-12 z-50 flex w-52 flex-col p-2">
        <Link className={link} href="/samples" onClick={close}>Sample roadmaps</Link>
        <Link className={link} href="/settings" onClick={close}>Settings</Link>
      </div>
    </details>
  );
}
