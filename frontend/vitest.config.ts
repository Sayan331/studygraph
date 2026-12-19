/** vitest.config.ts - unit tests for pure logic (headers, layout mapping, schemas). Component behaviour is checked with Playwright. */
import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  resolve: { alias: { "@": path.resolve(__dirname, ".") } },
  test: { include: ["tests/unit/**/*.test.ts"], environment: "node" },
});
