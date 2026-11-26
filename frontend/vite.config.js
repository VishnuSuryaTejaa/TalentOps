import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The app calls the API at same-origin "/api/...". In production Vercel routes /api to the
// FastAPI service (see vercel.json); in development Vite forwards /api to the local backend.
export default defineConfig({
  plugins: [tailwindcss(), react()],
  server: {
    proxy: {
      '/api': { target: process.env.VITE_DEV_API_TARGET || 'http://localhost:8000', changeOrigin: true },
    },
  },
})
