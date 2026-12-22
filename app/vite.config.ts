import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API is proxied so the browser sees one origin and the login cookie just works.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': process.env.API_TARGET ?? 'http://127.0.0.1:8000' } },
})
