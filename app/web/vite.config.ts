import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const ROOT = fileURLToPath(new URL('.', import.meta.url));
// The gateway's default bind (app/gateway). Override with BENI_GATEWAY=http://host:port.
const GATEWAY = process.env.BENI_GATEWAY ?? 'http://127.0.0.1:8770';

function walk(dir: string): string[] {
  let out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out = out.concat(walk(p));
    else out.push(p);
  }
  return out;
}

/**
 * Emits `sw.js` from `src/sw/sw-template.js` with the precache list (every built asset + public
 * file) and a content-derived version. Hand-rolled instead of workbox: small, no CDN, and the
 * "never touch /api" rule is explicit in one place.
 */
function serviceWorker(): Plugin {
  let publicDir = '';
  return {
    name: 'beni-service-worker',
    apply: 'build',
    enforce: 'post',
    configResolved(cfg) {
      publicDir = cfg.publicDir;
    },
    generateBundle(_opts, bundle) {
      const built = Object.keys(bundle).filter((f) => !f.endsWith('.map'));
      const pub = publicDir
        ? walk(publicDir).map((p) => relative(publicDir, p).split(sep).join('/'))
        : [];
      const files = [...new Set(['index.html', ...built, ...pub])]
        .filter((f) => f !== 'sw.js' && !f.startsWith('.'))
        .sort();
      const h = createHash('sha256');
      for (const f of files) {
        h.update(f);
        const item = bundle[f];
        if (item && item.type === 'asset') h.update(item.source);
        else if (item && item.type === 'chunk') h.update(item.code);
        else if (pub.includes(f)) h.update(readFileSync(join(publicDir, f)));
      }
      const version = h.digest('hex').slice(0, 12);
      const template = readFileSync(resolve(ROOT, 'src/sw/sw-template.js'), 'utf8');
      const source = template
        .replace('self.__PRECACHE__', JSON.stringify(files))
        .replace('__SW_VERSION__', version);
      this.emitFile({ type: 'asset', fileName: 'sw.js', source });
    },
  };
}

export default defineConfig({
  base: '/',
  plugins: [react(), serviceWorker()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': { target: GATEWAY, changeOrigin: true, ws: true },
    },
  },
  preview: {
    host: true,
    port: 4173,
    proxy: {
      '/api': { target: GATEWAY, changeOrigin: true, ws: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: true,
    target: 'es2022',
    chunkSizeWarningLimit: 800,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
