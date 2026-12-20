/**
 * playwright.config.ts - screenshot and click tests for the UI.
 * Why: the maintainer reviews every UI step as pictures (test-output/screens/). Uses the installed Microsoft Edge, so no browser download.
 * Run with the dev server already started: `npm run dev`, then `npm run shots`.
 */
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/shots",
  timeout: 60_000,
  workers: 1,
  reporter: "list",
  use: { baseURL: "http://localhost:3000", channel: "msedge", colorScheme: "dark" },
});
