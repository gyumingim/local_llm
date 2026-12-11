import fs from "node:fs";
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 배포용(vite preview) 캐시 규칙:
//  - /assets/* 는 파일 이름에 해시가 붙으므로 1 년 + immutable
//  - 그 외(index.html, sw.js, manifest 등)는 no-cache → 새 배포가 바로 보임
//  - /app/*.apk 는 dist 가 아니라 public/app 에서 바로 내보냄 → APK 만 바꿔도 다시 빌드할 필요 없음
// /api, /ws 는 건드리지 않음 (프록시가 압축보다 먼저라 SSE 스트리밍도 그대로 흘러감)
function prodCacheHeaders() {
  return {
    name: "prod-cache-headers",
    configurePreviewServer(server) {
      const publicDir = server.config.publicDir;
      server.middlewares.use((req, res, next) => {
        const url = (req.url || "/").split("?")[0];
        if (url.startsWith("/api") || url.startsWith("/ws")) return next();
        if (/^\/app\/[\w.-]+\.apk$/.test(url) && (req.method === "GET" || req.method === "HEAD")) {
          const file = path.join(publicDir, url);
          let st;
          try { st = fs.statSync(file); } catch { return next(); }
          if (!st.isFile()) return next();
          res.statusCode = 200;
          res.setHeader("Content-Type", "application/vnd.android.package-archive");
          res.setHeader("Content-Length", st.size);
          res.setHeader("Last-Modified", st.mtime.toUTCString());
          res.setHeader("Cache-Control", "no-cache");
          if (req.method === "HEAD") return res.end();
          return fs.createReadStream(file).pipe(res);
        }
        res.setHeader("Cache-Control", url.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache");
        next();
      });
    },
  };
}

// /api 요청과 /ws (작업 폴더 미리보기)는 FastAPI(8010)로 넘김. preview 는 server.proxy 를 그대로 물려받음.
export default defineConfig({
  plugins: [react(), prodCacheHeaders()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8010", "/ws": "http://localhost:8010" } },
  preview: { host: "127.0.0.1", port: 5173, strictPort: true },
});
