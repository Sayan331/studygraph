"use client";
/**
 * Reveal.tsx - the landing page's only motion: a block fades in, rises and settles from a slight zoom once it scrolls into view.
 * Modelled on a Webflow template (measured 20 Dec 2026: opacity 0 -> 1, translateY 5rem -> 0, scale 1.1 -> 1, ~0.55 s strong ease-out,
 * triggered near mid-screen). StudyGraph uses a calmer 48 px / 1.04 over 0.8 s. Under prefers-reduced-motion CSS shows the block as it is.
 * That is done in CSS, not by drawing something else: the server cannot know the preference, so its see-through starting style stayed on the
 * page and reduced-motion visitors saw nothing.
 */
import { motion } from "motion/react";
import type { ReactNode } from "react";

const EASE = [0.16, 1, 0.3, 1] as const;
const STILL = "motion-reduce:opacity-100! motion-reduce:transform-none!";

/** `eager`: fire as soon as any part is visible (for the hero frame, which peeks into the first screen); the default waits until it is 18% into the screen. */
export function Reveal({ children, delay = 0, className, eager = false }: { children: ReactNode; delay?: number; className?: string; eager?: boolean }) {
  return (
    <motion.div className={className ? `${className} ${STILL}` : STILL} initial={{ opacity: 0, y: 48, scale: 1.04 }} whileInView={{ opacity: 1, y: 0, scale: 1 }}
      viewport={{ once: true, margin: eager ? "0px" : "0px 0px -18% 0px" }} transition={{ duration: 0.8, delay, ease: EASE }}>
      {children}
    </motion.div>
  );
}
