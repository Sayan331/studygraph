/** settings.test.ts - the BYOK headers: key and provider always, model/thinking only when chosen, never a request without a key. */
import { describe, expect, it } from "vitest";
import { llmHeaders, MissingKeyError } from "@/lib/settings";

const base = { provider: "gemini", keys: { gemini: "KEY-1", anthropic: "KEY-2" }, choices: {} };

describe("llmHeaders", () => {
  it("sends only the key and provider when nothing was customised", () => {
    expect(llmHeaders(base)).toEqual({ "X-LLM-Key": "KEY-1", "X-LLM-Provider": "gemini" });
  });

  it("uses the key of the selected provider", () => {
    expect(llmHeaders({ ...base, provider: "anthropic" })["X-LLM-Key"]).toBe("KEY-2");
  });

  it("adds model and thinking headers only for non-default choices", () => {
    const h = llmHeaders({ ...base, choices: { gemini: { cheapModel: "", strongModel: "gemini/x", thinking: "high" as const } } });
    expect(h).toEqual({ "X-LLM-Key": "KEY-1", "X-LLM-Provider": "gemini", "X-LLM-Model-Strong": "gemini/x", "X-LLM-Thinking": "high" });
  });

  it("does not apply another provider's choices", () => {
    const h = llmHeaders({ ...base, choices: { anthropic: { cheapModel: "anthropic/c", strongModel: "", thinking: "low" as const } } });
    expect(Object.keys(h)).toEqual(["X-LLM-Key", "X-LLM-Provider"]);
  });

  it("refuses to build headers without a key", () => {
    expect(() => llmHeaders({ ...base, provider: "openai" })).toThrow(MissingKeyError);
  });
});

describe("clearAllKeys (sign-out)", () => {
  it("removes every saved key but keeps models and thinking choices", async () => {
    const { useSettings } = await import("@/lib/settings");
    useSettings.setState({ provider: "gemini", keys: { gemini: "K1", openai: "K2" }, choices: { gemini: { cheapModel: "m", strongModel: "", thinking: "low" } } });
    useSettings.getState().clearAllKeys();
    expect(useSettings.getState().keys).toEqual({});
    expect(useSettings.getState().choices.gemini?.cheapModel).toBe("m");
    expect(useSettings.getState().provider).toBe("gemini");
  });
});
