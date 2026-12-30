"use client";
import { usePathname } from "next/navigation";
import { Header } from "./Header";

export function AppHeader() {
  return usePathname() === "/" ? null : <Header />;
}
