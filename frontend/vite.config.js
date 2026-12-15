import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies /api and /hls to the API and MediaMTX so URLs stay
// relative. In production the API serves the built files itself.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:4000",
      "/hls": {
        target: "http://127.0.0.1:8888",
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/hls/, ""),
        // MediaMTX redirects with an absolute path; rewrite it to stay on /hls
        configure: (proxy) => {
          proxy.on("proxyRes", (proxyRes) => {
            const loc = proxyRes.headers.location;
            if (loc && loc.startsWith("/")) proxyRes.headers.location = "/hls" + loc;
          });
        },
      },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
