// Vite builds the React app into client/dist, which the Python server serves (contract section 2).
// During development (`npm run dev`) Vite serves the app and forwards the server endpoints to the
// Python server on port 8000, so both run side by side with hot reload.
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const SERVER = 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // reachable from phones on the same Wi-Fi
    proxy: {
      '/api': SERVER,
      '/events': SERVER,
      '/metrics': SERVER,
      '/dashboard': SERVER,
      '/ws': { target: SERVER.replace('http', 'ws'), ws: true },
    },
  },
});
