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
      clearAllKeys: () => set({ keys: {} }),                  // Clear stored keys on sign-out for shared devices.
      clearKey: (provider) => set((s) => ({ keys: Object.fromEntries(Object.entries(s.keys).filter(([k]) => k !== provider)) })),
      setChoice: (provider, patch) => set((s) => ({ choices: { ...s.choices, [provider]: { ...(s.choices[provider] ?? EMPTY_CHOICE), ...patch } } })),
    }),
    { name: "studygraph.settings.v1", skipHydration: true },   // Hydrate after mount to keep server and browser first renders aligned.
  ),
);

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
