// Date, time and number formatting. `date` fields are already Pacific calendar
// dates; `published_at` is ISO UTC and is rendered in the site time zone.
import { siteConfig } from './config';

const TZ = siteConfig.timezone || 'America/Los_Angeles';

function parseDay(date: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(date ?? ''));
  if (!m) return null;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12));
  return Number.isNaN(d.getTime()) ? null : d;
}

function fmtDay(date: string, opts: Intl.DateTimeFormatOptions): string {
  const d = parseDay(date);
  if (!d) return String(date ?? '');
  return new Intl.DateTimeFormat('en-US', { ...opts, timeZone: 'UTC' }).format(d);
}

/** "Saturday, December 5, 2026" */
export const longDate = (date: string) =>
  fmtDay(date, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });

/** "Sat, Dec 5, 2026" */
export const shortDate = (date: string) =>
  fmtDay(date, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });

/** "Saturday, December 5" */
export const dayOfMonth = (date: string) => fmtDay(date, { weekday: 'long', month: 'long', day: 'numeric' });

/** "December 2026" */
export const monthYear = (date: string) => fmtDay(date, { month: 'long', year: 'numeric' });

/** "5:10 PM PT" in the site time zone, or '' when the timestamp is missing or invalid. */
export function pacificTime(iso: unknown): string {
  if (typeof iso !== 'string' || !iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const t = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: TZ }).format(d);
  return `${t.replace(/ /g, ' ')} PT`;
}

/** Seconds to "4:50" or "1:02:03" (chapter timestamps). */
export function clock(seconds: unknown): string {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** Seconds to "12 min" / "1 hr 4 min". */
export function durationLabel(seconds: unknown): string {
  const total = Math.floor(Number(seconds) || 0);
  if (total <= 0) return '';
  if (total < 60) return `${total} sec`;
  const mins = Math.round(total / 60);
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h} hr ${m} min` : `${h} hr`;
}

/** Seconds to an ISO 8601 duration for <time datetime>. */
export function isoDuration(seconds: unknown): string {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  return `PT${Math.floor(total / 60)}M${total % 60}S`;
}

export function fileSize(bytes: unknown): string {
  const n = Number(bytes) || 0;
  if (n <= 0) return '';
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export const count = (n: unknown) => new Intl.NumberFormat('en-US').format(Number(n) || 0);

export const plural = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;
