"use client";
/**
 * Reveal.tsx - the landing page's only motion: a block fades in, rises and settles from a slight zoom once it scrolls into view.
 * Modelled on the maintainer's Webflow template (measured 20 Dec 2026: opacity 0 -> 1, translateY 5rem -> 0, scale 1.1 -> 1, ~0.55 s strong ease-out,
 * triggered near mid-screen). StudyGraph uses a calmer 48 px / 1.04 over 0.8 s. Under prefers-reduced-motion it renders a plain div.
 */
import { motion, useReducedMotion } from "motion/react";
import type { ReactNode } from "react";

const EASE = [0.16, 1, 0.3, 1] as const;

export function Reveal({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  const reduced = useReducedMotion();
  if (reduced) return <div className={className}>{children}</div>;
  return (
    <motion.div className={className} initial={{ opacity: 0, y: 48, scale: 1.04 }} whileInView={{ opacity: 1, y: 0, scale: 1 }}
      viewport={{ once: true, margin: "0px 0px -18% 0px" }} transition={{ duration: 0.8, delay, ease: EASE }}>
      {children}
    </motion.div>
  );
}
