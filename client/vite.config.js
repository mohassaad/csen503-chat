// Vite builds the React app into client/dist, which the Python server serves.
// During development (`npm run dev`), Vite serves the app itself and forwards /api and /ws to the
// Python server on port 8080, so both run side by side with hot reload.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // reachable from phones on the same Wi-Fi
    proxy: {
      '/api': 'http://localhost:8080',
      '/ws': { target: 'ws://localhost:8080', ws: true },
    },
  },
});
