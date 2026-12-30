import { ACCESS_URL } from "@/lib/access";

export function AccessLink({ children = "ask for access" }: { children?: React.ReactNode }) {
  return <a href={ACCESS_URL} target="_blank" rel="noopener noreferrer" className="underline hover:text-white">{children}</a>;
}
