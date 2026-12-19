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
  it("rejects a reply with a missing default", () => {
    expect(() => modelsView.parse({ ...good, providers: { gemini: { default_cheap: "x", models: [] } } })).toThrow();
  });
});
