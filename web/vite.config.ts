import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': process.env.API ?? 'http://127.0.0.1:8123' } },  // API=… to develop against another server
})
