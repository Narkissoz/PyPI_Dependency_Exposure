import { defineConfig } from 'vite';

// The findings charts import the committed result CSVs from ../results (see src/results.ts),
// so the dev server must be allowed to read the repository root.
export default defineConfig({
  base: './',
  server: { fs: { allow: ['..'] } },
  // The 3D graph chunk (three.js) is ~1.4 MB but loads only when 3D is chosen.
  build: { chunkSizeWarningLimit: 1500 },
});
