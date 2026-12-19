/** settings-form.test.ts - the model menu text shows the relative cost hint so nobody picks the priciest model by accident. */
import { describe, expect, it } from "vitest";
import { optionText } from "@/components/SettingsForm";

describe("optionText", () => {
  it("appends the cost hint", () => {
    expect(optionText({ label: "Claude Opus 5.5 (most capable, costs most)", cost_hint: "most expensive" })).toBe("Claude Opus 5.5 (most capable, costs most) · most expensive");
  });
  it("shows just the label when there is no hint, and the fallback when the model is unknown", () => {
    expect(optionText({ label: "X", cost_hint: "" })).toBe("X");
    expect(optionText(undefined, "raw-id")).toBe("raw-id");
  });
});
