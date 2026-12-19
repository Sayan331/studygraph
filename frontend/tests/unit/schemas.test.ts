/** schemas.test.ts - the API reply shapes accept what the backend sends and reject what it should never send. */
import { describe, expect, it } from "vitest";
import { modelsView } from "@/lib/schemas";

describe("modelsView", () => {
  const good = {
    providers: { gemini: { default_cheap: "gemini/a", default_strong: "gemini/b", models: [{ id: "gemini/a", label: "A", thinking: false, note: "" }] } },
    thinking_levels: ["default", "low", "medium", "high"],
  };
  it("accepts the GET /models shape", () => {
    expect(modelsView.parse(good).providers.gemini?.models).toHaveLength(1);
  });
  it("carries cost hints and the live-verified flag, with safe defaults for older servers", () => {
    const p = modelsView.parse({ ...good, providers: { openai: { default_cheap: "openai/a", default_strong: "openai/b", live_verified: false, models: [{ id: "openai/a", label: "A", thinking: true, note: "", cost_hint: "cheapest" }] } } }).providers.openai!;
    expect(p.live_verified).toBe(false);
    expect(p.models[0]!.cost_hint).toBe("cheapest");
    const old = modelsView.parse(good).providers.gemini!;
    expect(old.live_verified).toBe(true);
    expect(old.models[0]!.cost_hint).toBe("");
  });
  it("rejects a reply with a missing default", () => {
    expect(() => modelsView.parse({ ...good, providers: { gemini: { default_cheap: "x", models: [] } } })).toThrow();
  });
});
