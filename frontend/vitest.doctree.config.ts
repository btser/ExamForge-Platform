import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: { alias: { "@": `${process.cwd()}/src` } },
  test: {
    environment: "jsdom",
    include: ["src/components/rich-latex-editor/model/__tests__/*.nestedTables.test.ts"],
    clearMocks: true,
    restoreMocks: true,
    pool: "threads",
    maxWorkers: 1,
  },
});
