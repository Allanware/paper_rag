import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/auth": "http://localhost:8001",
      "/health": "http://localhost:8001",
      "/query": "http://localhost:8001",
      "/papers": "http://localhost:8001",
      "/projects": {
        target: "http://localhost:8001",
        bypass(req) {
          // Only proxy API requests (axios sends Accept: application/json)
          // Let browser navigations fall through to Vite/SPA
          if (req.headers.accept?.includes("text/html")) return req.url;
        },
      },
    },
  },
})
