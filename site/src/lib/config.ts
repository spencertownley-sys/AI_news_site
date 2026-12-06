// Site-wide settings from ../config.yaml (shared with the Python pipeline).
import fs from 'node:fs';
import path from 'node:path';
import { load as loadYaml } from 'js-yaml';

export interface SiteConfig {
  name: string;
  tagline: string;
  description: string;
  url: string;
  base: string;
  repo: string;
  timezone: string;
  language: string;
}

const DEFAULTS: SiteConfig = {
  name: 'The Context Window',
  tagline: 'AI news, ranked and verified. Twice a day.',
  description:
    'A free, no-login, twice-daily briefing on artificial intelligence with a companion podcast. Every item links to its sources.',
  url: 'https://spencertownley-sys.github.io',
  base: '/AI_news_site',
  repo: 'spencertownley-sys/AI_news_site',
  timezone: 'America/Los_Angeles',
  language: 'en',
};

/** Absolute path of the `site/` directory (set by astro.config.mjs, falls back to cwd). */
export const SITE_ROOT = process.env.TCW_SITE_ROOT || process.cwd();

function readConfig(): SiteConfig {
  const out: SiteConfig = { ...DEFAULTS };
  try {
    const raw = loadYaml(fs.readFileSync(path.join(SITE_ROOT, '..', 'config.yaml'), 'utf8')) as any;
    const site = raw && typeof raw === 'object' ? raw.site : null;
    if (site && typeof site === 'object') {
      for (const key of Object.keys(DEFAULTS) as (keyof SiteConfig)[]) {
        const v = site[key];
        if (typeof v === 'string' && v.trim()) out[key] = v.trim();
      }
    }
  } catch {
    // Missing or unreadable config: keep defaults.
  }
  out.url = out.url.replace(/\/+$/, '');
  return out;
}

export const siteConfig: SiteConfig = readConfig();

/** https URL of the GitHub repo, or null when config.site.repo is not an owner/name pair. */
export const repoUrl: string | null = /^[\w.-]+\/[\w.-]+$/.test(siteConfig.repo)
  ? `https://github.com/${siteConfig.repo}`
  : null;
