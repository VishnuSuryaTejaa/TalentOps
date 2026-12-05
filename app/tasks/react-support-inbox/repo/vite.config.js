import { defineConfig } from "vitest/config";

export default defineConfig({
  cacheDir: ".talentops/vite", // build and test caches stay out of the project's files
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.js"],
    pool: "threads",
  },
});
