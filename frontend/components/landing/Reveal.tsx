"use client";
import { motion } from "motion/react";
import type { ReactNode } from "react";

const EASE = [0.16, 1, 0.3, 1] as const;
const STILL = "motion-reduce:opacity-100! motion-reduce:transform-none!";

export function Reveal({ children, delay = 0, className, eager = false }: { children: ReactNode; delay?: number; className?: string; eager?: boolean }) {
  return (
    <motion.div className={className ? `${className} ${STILL}` : STILL} initial={{ opacity: 0, y: 48, scale: 1.04 }} whileInView={{ opacity: 1, y: 0, scale: 1 }}
      viewport={{ once: true, margin: eager ? "0px" : "0px 0px -18% 0px" }} transition={{ duration: 0.8, delay, ease: EASE }}>
      {children}
    </motion.div>
  );
}
