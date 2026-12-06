// The one place that knows about the deploy base path. Every internal link,
// asset, feed and audio URL goes through url().
import { siteConfig } from './config';

const BASE = import.meta.env.BASE_URL.replace(/\/+$/, '');

/**
 * Base-aware internal URL.
 *   url()                       -> /AI_news_site/
 *   url('archive')              -> /AI_news_site/archive/
 *   url('editions/x#item')      -> /AI_news_site/editions/x/#item
 *   url('feed.xml')             -> /AI_news_site/feed.xml
 * Page paths get a trailing slash (trailingSlash: 'always'); file paths do not.
 */
export function url(path = ''): string {
  let rest = String(path).replace(/^\/+/, '');
  let suffix = '';
  const cut = rest.search(/[?#]/);
  if (cut !== -1) {
    suffix = rest.slice(cut);
    rest = rest.slice(0, cut);
  }
  const lastSegment = rest.split('/').pop() ?? '';
  if (rest && !rest.endsWith('/') && !lastSegment.includes('.')) rest += '/';
  return `${BASE}/${rest}${suffix}`;
}

/** Fully qualified URL (origin + base + path), for feed and canonical links. */
export function absUrl(path = ''): string {
  return `${siteConfig.url}${url(path)}`;
}

/** Returns the URL only if it is a well-formed http(s) URL, otherwise null. */
export function safeHttpUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!/^https?:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Resolve podcast.audio_url, which is either an absolute http(s) URL or a
 * path relative to the site base (e.g. "audio/2026-12-05-am.mp3").
 */
export function resolveAudioUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (/^[a-z][a-z0-9+.-]*:/i.test(trimmed) || trimmed.startsWith('//')) {
    return safeHttpUrl(trimmed);
  }
  let rel = trimmed.replace(/^(\.\/)+/, '');
  // Tolerate a path that already includes the base ("/AI_news_site/audio/x.mp3").
  if (BASE && (rel === BASE || rel.startsWith(`${BASE}/`))) rel = rel.slice(BASE.length);
  rel = rel.replace(/^\/+/, '');
  if (!rel || rel.split('/').includes('..')) return null;
  return `${BASE}/${rel}`;
}
