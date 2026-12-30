import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/shots",
  timeout: 60_000,
  workers: 1,
  reporter: "list",
  use: { baseURL: "http://localhost:3000", channel: "msedge", colorScheme: "dark" },
});
