"use client";
/**
 * AppHeader.tsx - shows the app's top bar on every page except the landing page, which has its own navigation (components/landing/LandingNav.tsx).
 */
import { usePathname } from "next/navigation";
import { Header } from "./Header";

export function AppHeader() {
  return usePathname() === "/" ? null : <Header />;
}
