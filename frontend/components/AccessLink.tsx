/**
 * AccessLink.tsx - the "ask for access" link, shown wherever a visitor learns that building a roadmap is invite-only.
 * Why: saying "invite-only" with nothing to do about it is a dead end. Reading and ticking need no invitation.
 */
import { ACCESS_URL } from "@/lib/access";

export function AccessLink({ children = "ask for access" }: { children?: React.ReactNode }) {
  return <a href={ACCESS_URL} target="_blank" rel="noopener noreferrer" className="underline hover:text-white">{children}</a>;
}
