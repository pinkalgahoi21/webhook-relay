import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const backendTarget = env.BACKEND_PROXY_URL || 'http://localhost:8000';

  return {
    plugins: [react()],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      port: 5173,
      proxy: {
        '^/(?:docs(?:/.*)?|redoc|openapi\\.json)$': {
          target: backendTarget,
          changeOrigin: true,
        },
        // Proxy /api/* calls to backend root (e.g. /api/auth/login -> http://localhost:8000/auth/login)
        '^/api(?:/|$)': {
          target: backendTarget,
          changeOrigin: true,
          rewrite: (p) => p.replace(/^\/api(?=\/|$)/, ''),
        },
      },
    },
  };
});
