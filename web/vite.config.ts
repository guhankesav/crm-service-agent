import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The API runs on :8000; proxying /graphql (HTTP and WebSocket) keeps the browser on one origin.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/graphql': { target: 'http://localhost:8000', ws: true } } },
})
