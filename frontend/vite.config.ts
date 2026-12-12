import { defineConfig } from 'vitest/config';

export default defineConfig(({ mode }) => ({
  define: {
    // build-time switch: the demo panel ships only in `--mode demo` builds.
    __DEMO_BUILD__: JSON.stringify(mode === 'demo'),
  },
  server: {
    port: 5173,
    fs: {
      allow: ['..'],
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: 'node',
    include: ['tests/**/*.test.ts'],
  },
}));
