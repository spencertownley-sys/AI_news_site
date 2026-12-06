// @ts-check
import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { load as loadYaml } from 'js-yaml';

// Site-wide settings live in ../config.yaml and are shared with the Python pipeline.
const siteRoot = path.dirname(fileURLToPath(import.meta.url));
// Let src/lib find config.yaml and the data dir no matter where the build is started from.
process.env.TCW_SITE_ROOT = siteRoot;

/** @type {{ url?: string, base?: string }} */
let siteConfig = {};
try {
  const raw = loadYaml(readFileSync(path.join(siteRoot, '..', 'config.yaml'), 'utf8'));
  if (raw && typeof raw === 'object' && 'site' in raw && raw.site && typeof raw.site === 'object') {
    siteConfig = /** @type {any} */ (raw.site);
  }
} catch (err) {
  console.warn(`[tcw] could not read ../config.yaml, using defaults: ${String(err)}`);
}

const site = String(siteConfig.url || 'https://spencertownley-sys.github.io').replace(/\/+$/, '');
const baseRaw = String(siteConfig.base ?? '/AI_news_site').trim().replace(/^\/+|\/+$/g, '');
const base = baseRaw ? `/${baseRaw}` : '/';

export default defineConfig({
  site,
  base,
  trailingSlash: 'always',
  output: 'static',
  // A dry run builds from, and into, directories that git does not track.
  publicDir: process.env.TCW_PUBLIC_DIR || './public',
  outDir: process.env.TCW_OUT_DIR || './dist',
  build: { format: 'directory' },
  redirects: {
    // There is no edition index page; the archive is the index.
    '/editions/': `${base === '/' ? '' : base}/archive/`,
  },
  vite: {
    plugins: [tailwindcss()],
  },
});
