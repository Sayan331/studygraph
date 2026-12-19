/**
 * settings.ts - the learner's BYOK settings (provider, keys, models, thinking level), kept in this browser only.
 * Why: StudyGraph never stores a user's LLM key on its server. The key lives in localStorage and is attached to requests as the
 * X-LLM-Key header by `llmHeaders` below, and nowhere else (not in URLs, not in React Query keys, not in logs).
 * Keys are stored per provider so switching provider does not lose the other one. Models and thinking are per provider too.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type ThinkingLevel = "default" | "low" | "medium" | "high";

export type ProviderChoice = { cheapModel: string; strongModel: string; thinking: ThinkingLevel };

export type SettingsState = {
  provider: string;
  keys: Record<string, string>;
  choices: Record<string, ProviderChoice>;
  setProvider: (p: string) => void;
  setKey: (provider: string, key: string) => void;
  clearKey: (provider: string) => void;
  clearAllKeys: () => void;
  setChoice: (provider: string, patch: Partial<ProviderChoice>) => void;
};

export const EMPTY_CHOICE: ProviderChoice = { cheapModel: "", strongModel: "", thinking: "default" };

export const useSettings = create<SettingsState>()(
  persist(
    (set) => ({
      provider: "gemini",
      keys: {},
      choices: {},
      setProvider: (provider) => set({ provider }),
      setKey: (provider, key) => set((s) => ({ keys: { ...s.keys, [provider]: key } })),
      clearAllKeys: () => set({ keys: {} }),                  // sign-out: the next person on a shared computer must not be able to use this key
      clearKey: (provider) => set((s) => ({ keys: Object.fromEntries(Object.entries(s.keys).filter(([k]) => k !== provider)) })),
      setChoice: (provider, patch) => set((s) => ({ choices: { ...s.choices, [provider]: { ...(s.choices[provider] ?? EMPTY_CHOICE), ...patch } } })),
    }),
    { name: "studygraph.settings.v1", skipHydration: true },   // hydrated after mount (see useHydrated) so server and browser first renders match
  ),
);

/** The BYOK headers for one request. Model/thinking headers are sent only when the learner chose something other than the default. */
export function llmHeaders(s: Pick<SettingsState, "provider" | "keys" | "choices">): Record<string, string> {
  const key = s.keys[s.provider];
  if (!key) throw new MissingKeyError();
  const choice = s.choices[s.provider] ?? EMPTY_CHOICE;
  const headers: Record<string, string> = { "X-LLM-Key": key, "X-LLM-Provider": s.provider };
  if (choice.cheapModel) headers["X-LLM-Model-Cheap"] = choice.cheapModel;
  if (choice.strongModel) headers["X-LLM-Model-Strong"] = choice.strongModel;
  if (choice.thinking !== "default") headers["X-LLM-Thinking"] = choice.thinking;
  return headers;
}

export class MissingKeyError extends Error {
  constructor() {
    super("No API key is set for this provider. Add one in Settings.");
    this.name = "MissingKeyError";
  }
}
