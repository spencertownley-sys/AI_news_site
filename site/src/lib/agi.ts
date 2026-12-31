/**
 * Data and chart geometry for the Road to AGI page. Reads data/agi/ (written by pipeline/agi.py).
 * Charts are plain SVG computed at build time; a small script on the page adds hover readouts.
 */
import fs from 'node:fs';
import path from 'node:path';
import { load as yamlLoad } from 'js-yaml';
import { DATA_DIR } from './data';

export interface ForecastRow {
  date: string;
  median: string | null;
  p25: string | null;
  p75: string | null;
  pBefore2030: number | null;
  probs: Record<string, number>;
}
export interface MetrModel {
  name: string;
  date: string;
  minutes: number;
  low: number;
  high: number;
  sota: boolean;
}
export interface MentionWeek {
  week: string;
  items: number;
  mentions: number;
}

function readLines(file: string): Record<string, unknown>[] {
  try {
    return fs
      .readFileSync(path.join(DATA_DIR, 'agi', file), 'utf8')
      .split('\n')
      .filter((l) => l.trim())
      .map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}
function readObj(file: string): Record<string, unknown> {
  try {
    return JSON.parse(fs.readFileSync(path.join(DATA_DIR, 'agi', file), 'utf8'));
  } catch {
    return {};
  }
}
const isDate = (v: unknown): v is string => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v);

export const forecasts: ForecastRow[] = readLines('manifold.jsonl')
  .filter((r) => isDate(r.date))
  .map((r) => ({
    date: r.date as string,
    median: isDate(r.median) ? r.median : null,
    p25: isDate(r.p25) ? r.p25 : null,
    p75: isDate(r.p75) ? r.p75 : null,
    pBefore2030: typeof r.p_before_2030 === 'number' ? r.p_before_2030 : null,
    probs: (r.probs && typeof r.probs === 'object' ? r.probs : {}) as Record<string, number>,
  }));

/** Whole days between an ISO date and the day the site is built; null when there is no date. */
export const daysOld = (d: string | null) => (d ? Math.floor((Date.now() - t(d)) / 864e5) : null);

/** "claude_opus_4_6_inspect" -> "Claude Opus 4.6"; "gpt_5_2025_08_07_inspect" -> "GPT-5". */
export function modelName(key: string): string {
  const parts = key
    .replace(/_inspect$/, '')
    .replace(/_(\d{8}|\d{4}_\d{2}_\d{2})$/, '')
    .split('_');
  const out: string[] = [];
  for (const p of parts) {
    const prev = out[out.length - 1];
    if (/^\d+$/.test(p) && prev && /\d$/.test(prev)) out[out.length - 1] = `${prev}.${p}`;
    else out.push(p);
  }
  let s = out
    .map((w) => (/^(gpt|o\d)$/i.test(w) ? w.toUpperCase().replace(/^O/, 'o') : w[0].toUpperCase() + w.slice(1)))
    .join(' ');
  s = s.replace(/^GPT (\S)/, 'GPT-$1').replace(/^Gpt(\d)/, 'GPT-$1').replace(/ Early$/, ' (early)');
  return s.replace(/^GPT2$/, 'GPT-2');
}

const metrRaw = readObj('metr.json');
export const metr = {
  checked: isDate(metrRaw.checked) ? metrRaw.checked : null,
  doublingDays: typeof metrRaw.doubling_days === 'number' ? metrRaw.doubling_days : null,
  doublingLow: typeof metrRaw.doubling_low === 'number' ? metrRaw.doubling_low : null,
  doublingHigh: typeof metrRaw.doubling_high === 'number' ? metrRaw.doubling_high : null,
  models: (Array.isArray(metrRaw.models) ? metrRaw.models : [])
    .filter((m: Record<string, unknown>) => isDate(m.release_date) && typeof m.minutes === 'number' && m.minutes > 0)
    .map(
      (m: Record<string, unknown>): MetrModel => ({
        name: modelName(String(m.model)),
        date: m.release_date as string,
        minutes: m.minutes as number,
        low: Number(m.low) || 0,
        high: Number(m.high) || 0,
        sota: Boolean(m.sota),
      }),
    ),
};

const mentionsRaw = readObj('mentions.json');
export const mentionWeeks: MentionWeek[] = (Array.isArray(mentionsRaw.weeks) ? mentionsRaw.weeks : [])
  .filter((w: Record<string, unknown>) => isDate(w.week))
  .map((w: Record<string, unknown>) => ({ week: w.week as string, items: Number(w.items) || 0, mentions: Number(w.mentions) || 0 }));
export const mentionsUpdated = isDate(mentionsRaw.updated) ? mentionsRaw.updated : null;
export const mentionTerms = typeof mentionsRaw.terms === 'string' ? mentionsRaw.terms : '';

// ---------------------------------------------------------------- formatting

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const t = (d: string) => Date.parse(`${d}T00:00:00Z`);
export const monthYear = (d: string | null) => (d ? `${MONTHS[Number(d.slice(5, 7)) - 1]} ${d.slice(0, 4)}` : 'after 2048');
export const dayMonthYear = (d: string) => `${MONTHS[Number(d.slice(5, 7)) - 1]} ${Number(d.slice(8, 10))}, ${d.slice(0, 4)}`;
export function duration(minutes: number): string {
  if (minutes < 1) return `${Math.round(minutes * 60)} sec`;
  if (minutes < 60) return `${Math.round(minutes)} min`;
  const h = minutes / 60;
  return h < 10 ? `${h.toFixed(1)} hr` : `${Math.round(h)} hr`;
}
/** Decimal year of an ISO date, for the forecast chart's y axis. */
export const yearOf = (d: string) => 1970 + t(d) / (365.2425 * 864e5);

// ------------------------------------------------------------ reading list (data/reading/agi.yaml)
export interface Reading {
  title: string;
  by: string;
  year: number;
  url: string;
  note: string;
}
export interface ReadingGroup {
  key: string;
  title: string;
  intro: string;
  items: Reading[];
}
export const readingGroups: ReadingGroup[] = (() => {
  try {
    const doc = yamlLoad(fs.readFileSync(path.join(DATA_DIR, 'reading', 'agi.yaml'), 'utf8')) as { groups?: unknown };
    const groups = Array.isArray(doc?.groups) ? (doc.groups as Record<string, unknown>[]) : [];
    return groups.map((g) => ({
      key: String(g.key ?? ''),
      title: String(g.title ?? ''),
      intro: String(g.intro ?? ''),
      items: (Array.isArray(g.items) ? (g.items as Record<string, unknown>[]) : [])
        .map((r) => ({ title: String(r.title ?? ''), by: String(r.by ?? ''), year: Number(r.year) || 0, url: String(r.url ?? ''), note: String(r.note ?? '') }))
        .filter((r) => r.title && /^https?:\/\//.test(r.url))
        .sort((a, b) => a.year - b.year),
    })).filter((g) => g.key && g.items.length);
  } catch {
    return [];
  }
})();
