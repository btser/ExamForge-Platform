import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: { alias: { "@": `${process.cwd()}/src` } },
  test: {
    environment: "jsdom",
    include: ["src/lib/__tests__/*upload-rag.test.ts", "src/hooks/__tests__/*useUploadRag.test.tsx", "src/app/questions/upload/__tests__/*upload-rag-ui.test.tsx"],
    clearMocks: true,
    restoreMocks: true,
    pool: "threads",
    maxWorkers: 1,
  },
});
