// Build-time loader for the pipeline's data directory.
//
//   <data>/editions/<id>/edition.json
//   <data>/editions/<id>/items.jsonl
//   <data>/editions/<id>/sources.json
//   <data>/corrections.yaml
//
// Everything in these files is collected or model-written text, so it is
// treated as untrusted: every field is type-checked here, strings are only
// ever rendered as escaped text, and only http(s) URLs survive as links.
import fs from 'node:fs';
import path from 'node:path';
import { load as loadYaml, JSON_SCHEMA } from 'js-yaml';
import { SITE_ROOT } from './config';
import { resolveAudioUrl, safeHttpUrl } from './url';

// ---------------------------------------------------------------- types

export type Tier = 'primary' | 'press' | 'social' | 'other';
export type Confidence = 'confirmed' | 'reported' | 'unconfirmed';
export type EditionKind = 'am' | 'pm' | 'weekly' | 'other';

export interface SourceRef {
  /** Validated http(s) URL, or null when the pipeline gave something else. */
  url: string | null;
  publisher: string;
  tier: Tier;
}

export interface Item {
  id: string;
  type: string;
  section: string;
  rank: number;
  title: string;
  summary: string;
  why: string;
  sources: SourceRef[];
  entities: string[];
  topics: string[];
  confidence: Confidence | null;
  edition: string;
  /** Set when the item continues a story from an earlier edition. */
  thread: Thread | null;
}

export interface Thread {
  /** Day of the story, counting the day it first appeared as day 1. */
  day: number;
  /** Earlier items in the story, oldest first. */
  earlier: { id: string; edition: string; title: string }[];
}

export interface Section {
  key: string;
  title: string;
  items: Item[];
}

/** One entry of The Hype: a story and how much it is being talked about. Counts only. */
export interface HypeEntry {
  title: string;
  url: string;
  publisher: string;
  /** Hacker News thread, when there is one. */
  discussionUrl: string | null;
  signals: { label: string; count: number }[];
}

export interface Chapter {
  start: number;
  title: string;
}

export interface Podcast {
  status: 'ready' | 'pending' | 'skipped';
  audioUrl: string | null;
  durationSeconds: number;
  bytes: number;
  title: string;
  description: string;
  chapters: Chapter[];
}

export interface Verifier {
  severity: 'ok' | 'nit' | 'hold' | null;
  summary: string;
  counts: { label: string; value: number }[];
  notes: string[];
}

export interface Stats {
  collected: number | null;
  clusters: number | null;
  sources: { name: string; count: number }[];
  /** Collectors that returned nothing; null when the pipeline did not report gaps. */
  gaps: string[] | null;
}

export interface Edition {
  id: string;
  kind: EditionKind;
  label: string;
  date: string;
  title: string;
  headline: string;
  publishedAt: string;
  mode: 'full' | 'digest';
  sixtySecondRead: string[];
  sections: Section[];
  hype: HypeEntry[];
  items: Item[];
  podcast: Podcast;
  verifier: Verifier | null;
  stats: Stats | null;
  /** From sources.json, or derived from the items when that file is missing. */
  sources: SourceRef[];
}

export interface Correction {
  date: string;
  edition: string;
  itemId: string;
  original: string;
  correction: string;
}

// -------------------------------------------------------------- helpers

const str = (v: unknown): string => (typeof v === 'string' ? v.trim() : typeof v === 'number' ? String(v) : '');
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : Number(v) || 0);
const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const strList = (v: unknown): string[] => arr(v).map(str).filter(Boolean);
const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};

function warn(message: string) {
  console.warn(`[tcw] ${message}`);
}

const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** Item ids become HTML id attributes and URL fragments. */
export function anchorId(id: string): string {
  return id.replace(/[^A-Za-z0-9_.-]+/g, '-');
}

const KIND_LABEL: Record<string, string> = {
  am: 'Morning Brief',
  pm: 'Evening Edition',
  weekly: 'Weekly Roll-up',
};
const KIND_ORDER: Record<string, number> = { am: 0, weekly: 1, other: 2, pm: 3 };

const SECTION_TITLES: Record<string, string> = {
  top: 'The News',
  company: 'From the Companies',
  releases: 'Releases & Models',
  research: 'Research',
  projects: 'Projects & Open Source',
  policy: 'Policy & Regulation',
  money: 'Money & Markets',
  pulse: 'Social Pulse',
  quick: 'Quick Hits',
};
const SECTION_ORDER = Object.keys(SECTION_TITLES);

const SIGNALS: [string, string, string][] = [
  ['news_outlets', 'news outlet', 'news outlets'],
  ['social_posts', 'Bluesky or Threads post', 'Bluesky or Threads posts'],
  ['social_engagement', 'like or repost', 'likes and reposts'],
  ['mastodon_shares', 'Mastodon share', 'Mastodon shares'],
  ['x_posts', 'X post cited by Techmeme or AINews', 'X posts cited by Techmeme or AINews'],
  ['linkedin_posts', 'LinkedIn post cited by Techmeme', 'LinkedIn posts cited by Techmeme'],
  ['hn_points', 'Hacker News point', 'Hacker News points'],
  ['hn_comments', 'Hacker News comment', 'Hacker News comments'],
  ['reddit_points', 'point of Reddit activity', 'points of Reddit activity'],
  ['videos', 'YouTube video', 'YouTube videos'],
  ['podcast_episodes', 'podcast episode', 'podcast episodes'],
];

function parseHype(v: unknown): HypeEntry[] {
  const out: HypeEntry[] = [];
  for (const raw of arr(v)) {
    const h = obj(raw);
    const url = safeHttpUrl(h.url);
    const title = str(h.title);
    if (!url || !title) continue;
    const sig = obj(h.signals);
    const signals = SIGNALS.map(([key, one, many]) => {
      const count = Math.max(0, Math.round(num(sig[key])));
      return { label: count === 1 ? one : many, count };
    }).filter((s) => s.count > 0);
    out.push({ title, url, publisher: str(h.publisher), discussionUrl: safeHttpUrl(h.discussion_url), signals });
  }
  return out.slice(0, 10);
}

function tier(v: unknown): Tier {
  const t = str(v).toLowerCase();
  return t === 'primary' || t === 'press' || t === 'social' ? t : 'other';
}

function parseSource(raw: unknown): SourceRef | null {
  const s = obj(raw);
  const url = safeHttpUrl(s.url);
  let publisher = str(s.publisher);
  if (!publisher && url) publisher = new URL(url).hostname.replace(/^www\./, '');
  if (!publisher && !url) return null;
  return { url, publisher, tier: tier(s.tier) };
}

/** De-duplicate sources by URL (or by publisher when there is no usable URL). */
export function dedupeSources(sources: SourceRef[]): SourceRef[] {
  const seen = new Set<string>();
  const out: SourceRef[] = [];
  for (const s of sources) {
    const key = s.url ? `u:${s.url}` : `p:${s.publisher.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(s);
  }
  return out;
}

export function sourcesOf(items: Item[]): SourceRef[] {
  return dedupeSources(items.flatMap((i) => i.sources));
}

// ---------------------------------------------------------------- loading

/** Data dir: TCW_DATA_DIR if set, else ../data relative to site/. */
export const DATA_DIR = process.env.TCW_DATA_DIR
  ? path.resolve(process.env.TCW_DATA_DIR)
  : path.resolve(SITE_ROOT, '..', 'data');

function readJson(file: string): unknown {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (err) {
    if ((err as NodeJS.ErrnoException)?.code !== 'ENOENT') warn(`could not parse ${file}: ${String(err)}`);
    return null;
  }
}

/** Owner's choice: trending repositories link to a Google search for "owner/repo", not to GitHub itself. */
export function repoSearchUrl(url: string): string {
  const m = /^https?:\/\/(?:www\.)?github\.com\/([\w.-]+)\/([\w.-]+)/i.exec(url);
  if (!m) return url;
  return `https://www.google.com/search?q=${encodeURIComponent(`${m[1]}/${m[2].replace(/\.git$/, '')} GitHub`)}`;
}

function parseItem(raw: unknown, editionId: string): Item | null {
  const r = obj(raw);
  const id = str(r.id);
  const title = str(r.title);
  if (!id || !title) return null;
  const confidence = str(r.confidence).toLowerCase();
  return {
    id,
    type: str(r.type).toLowerCase() || 'story',
    section: str(r.section).toLowerCase(),
    rank: num(r.rank),
    title,
    summary: str(r.summary),
    why: str(r.why_it_matters),
    sources: dedupeSources(
      arr(r.sources)
        .map(parseSource)
        .filter((s): s is SourceRef => s !== null)
        .map((s) =>
          str(r.type).toLowerCase() === 'project' && s.url && repoSearchUrl(s.url) !== s.url
            ? { url: repoSearchUrl(s.url), publisher: 'Google search', tier: 'other' as Tier }
            : s,
        ),
    ),
    entities: [...new Set(strList(r.entities))],
    topics: [...new Set(strList(r.topics))],
    confidence:
      confidence === 'confirmed' || confidence === 'reported' || confidence === 'unconfirmed' ? confidence : null,
    edition: editionId,
    thread: parseThread(r.thread),
  };
}

function parseThread(raw: unknown): Thread | null {
  const r = obj(raw);
  const earlier = arr(r.earlier)
    .map((e) => obj(e))
    .map((e) => ({ id: str(e.id), edition: str(e.edition), title: str(e.title) }))
    .filter((e) => e.id && e.edition);
  if (!earlier.length) return null;
  return { day: Math.max(1, num(r.day) || 1), earlier };
}

function readItems(file: string, editionId: string): Item[] {
  let text: string;
  try {
    text = fs.readFileSync(file, 'utf8');
  } catch {
    return [];
  }
  const items: Item[] = [];
  const seen = new Set<string>();
  text.split(/\r?\n/).forEach((line, index) => {
    if (!line.trim()) return;
    try {
      const item = parseItem(JSON.parse(line), editionId);
      if (item && !seen.has(item.id)) {
        seen.add(item.id);
        items.push(item);
      }
    } catch {
      warn(`skipping malformed line ${index + 1} of ${file}`);
    }
  });
  return items;
}

function parsePodcast(raw: unknown, editionId: string): Podcast {
  const p = obj(raw);
  const audioUrl = resolveAudioUrl(p.audio_url);
  let status = str(p.status).toLowerCase();
  if (status !== 'ready' && status !== 'pending') status = 'skipped';
  if (status === 'ready' && !audioUrl) {
    warn(`edition ${editionId}: podcast is "ready" but audio_url is missing or unusable; hiding the player`);
    status = 'skipped';
  }
  const chapters = arr(p.chapters)
    .map((c) => ({ start: Math.max(0, num(obj(c).start)), title: str(obj(c).title) }))
    .filter((c) => c.title)
    .sort((a, b) => a.start - b.start);
  return {
    status: status as Podcast['status'],
    audioUrl,
    durationSeconds: Math.max(0, num(p.duration_seconds)),
    bytes: Math.max(0, num(p.bytes)),
    title: str(p.title),
    description: str(p.description),
    chapters,
  };
}

function parseVerifier(raw: unknown): Verifier | null {
  if (!raw || typeof raw !== 'object') return null;
  const v = obj(raw);
  const severity = str(v.severity).toLowerCase();
  const counts = Object.entries(obj(v.counts))
    .filter(([, value]) => typeof value === 'number')
    .map(([label, value]) => ({ label, value: value as number }));
  return {
    severity: severity === 'ok' || severity === 'nit' || severity === 'hold' ? severity : null,
    summary: str(v.summary),
    counts,
    notes: strList(v.notes),
  };
}

function parseStats(raw: unknown): Stats | null {
  if (!raw || typeof raw !== 'object') return null;
  const s = obj(raw);
  return {
    collected: numOrNull(s.collected),
    clusters: numOrNull(s.clusters),
    sources: Object.entries(obj(s.sources))
      .filter(([, value]) => typeof value === 'number')
      .map(([name, value]) => ({ name, count: value as number }))
      .sort((a, b) => b.count - a.count),
    gaps: Array.isArray(s.gaps) ? strList(s.gaps) : null,
  };
}

function buildSections(raw: unknown, items: Item[]): Section[] {
  const byId = new Map(items.map((i) => [i.id, i]));
  const sections: Section[] = [];
  const used = new Set<string>();
  for (const entry of arr(raw)) {
    const s = obj(entry);
    const key = str(s.key).toLowerCase();
    const sectionItems = strList(s.item_ids)
      .map((id) => byId.get(id))
      .filter((i): i is Item => !!i && !used.has(i.id));
    sectionItems.forEach((i) => used.add(i.id));
    if (!key || sectionItems.length === 0) continue;
    sections.push({ key, title: str(s.title) || SECTION_TITLES[key] || key, items: sectionItems });
  }
  if (sections.length > 0) return sections;

  // No usable section list: fall back to each item's own `section`, in the standard order.
  const groups = new Map<string, Item[]>();
  for (const item of [...items].sort((a, b) => a.rank - b.rank)) {
    const key = item.section || 'quick';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(item);
  }
  const order = (k: string) => (SECTION_ORDER.includes(k) ? SECTION_ORDER.indexOf(k) : SECTION_ORDER.length);
  return [...groups.entries()]
    .sort((a, b) => order(a[0]) - order(b[0]))
    .map(([key, list]) => ({ key, title: SECTION_TITLES[key] || key, items: list }));
}

function readEdition(dir: string, dirName: string): Edition | null {
  const raw = readJson(path.join(dir, 'edition.json'));
  if (!raw || typeof raw !== 'object') return null;
  const e = obj(raw);
  // Render ONLY published editions. Held and draft editions never reach the site.
  if (str(e.status).toLowerCase() !== 'published') return null;

  const id = str(e.id) || dirName;
  if (!SAFE_ID.test(id)) {
    warn(`skipping edition with unusable id in ${dir}`);
    return null;
  }
  const date = str(e.date) || (/^\d{4}-\d{2}-\d{2}/.exec(id)?.[0] ?? '');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    warn(`skipping edition ${id}: missing or malformed date`);
    return null;
  }
  const kindRaw = str(e.kind).toLowerCase();
  const kind: EditionKind = kindRaw === 'am' || kindRaw === 'pm' || kindRaw === 'weekly' ? kindRaw : 'other';

  const items = readItems(path.join(dir, 'items.jsonl'), id);
  const sections = buildSections(e.sections, items);
  const shown = sections.flatMap((s) => s.items);

  const sourcesFile = obj(readJson(path.join(dir, 'sources.json')));
  const listed = arr(sourcesFile.sources)
    .map(parseSource)
    .filter((s): s is SourceRef => s !== null);
  const sources = dedupeSources(listed.length > 0 ? listed : shown.flatMap((i) => i.sources));

  const label = str(e.label) || KIND_LABEL[kind] || 'Edition';
  return {
    id,
    kind,
    label,
    date,
    title: str(e.title) || label,
    headline: str(e.headline) || str(e.title) || label,
    publishedAt: str(e.published_at),
    mode: str(e.mode).toLowerCase() === 'digest' ? 'digest' : 'full',
    sixtySecondRead: strList(e.sixty_second_read),
    sections,
    hype: parseHype(e.hype),
    items: shown,
    podcast: parsePodcast(e.podcast, id),
    verifier: parseVerifier(e.verifier),
    stats: parseStats(e.stats),
    sources,
  };
}

function loadEditions(): Edition[] {
  const root = path.join(DATA_DIR, 'editions');
  let names: string[] = [];
  try {
    names = fs
      .readdirSync(root, { withFileTypes: true })
      .filter((d) => d.isDirectory())
      .map((d) => d.name);
  } catch {
    warn(`no editions directory at ${root}; building the "coming soon" site`);
    return [];
  }
  const editions: Edition[] = [];
  const seen = new Set<string>();
  for (const name of names.sort()) {
    try {
      const edition = readEdition(path.join(root, name), name);
      if (!edition || seen.has(edition.id)) continue;
      seen.add(edition.id);
      editions.push(edition);
    } catch (err) {
      warn(`skipping edition ${name}: ${String(err)}`);
    }
  }
  const stamp = (e: Edition) => Date.parse(e.publishedAt) || 0;
  // Newest first: by Pacific date, then publish time, then am < weekly < pm.
  editions.sort(
    (a, b) =>
      b.date.localeCompare(a.date) ||
      stamp(b) - stamp(a) ||
      (KIND_ORDER[b.kind] ?? 0) - (KIND_ORDER[a.kind] ?? 0) ||
      b.id.localeCompare(a.id),
  );
  return editions;
}

function loadCorrections(): Correction[] {
  let text: string;
  try {
    text = fs.readFileSync(path.join(DATA_DIR, 'corrections.yaml'), 'utf8');
  } catch {
    return [];
  }
  try {
    // JSON_SCHEMA keeps unquoted dates as plain strings.
    const doc = obj(loadYaml(text, { schema: JSON_SCHEMA }));
    return arr(doc.corrections)
      .map((c) => {
        const r = obj(c);
        return {
          date: str(r.date).slice(0, 10),
          edition: str(r.edition),
          itemId: str(r.item_id),
          original: str(r.original),
          correction: str(r.correction),
        };
      })
      .filter((c) => c.correction || c.original)
      .sort((a, b) => b.date.localeCompare(a.date));
  } catch (err) {
    warn(`could not parse corrections.yaml: ${String(err)}`);
    return [];
  }
}

/** Published editions, newest first. */
export const editions: Edition[] = loadEditions();
export const latestEdition: Edition | null = editions[0] ?? null;
export const corrections: Correction[] = loadCorrections();

const editionById = new Map(editions.map((e) => [e.id, e]));
export const getEdition = (id: string): Edition | undefined => editionById.get(id);

/** Every rendered item of every published edition, newest edition first. */
export const allItems: Item[] = editions.flatMap((e) => e.items);

// ----------------------------------------------------------------- topics

export function slugify(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '');
}

export interface Topic {
  slug: string;
  name: string;
  items: Item[];
}

function buildTopics(): Topic[] {
  const bySlug = new Map<string, { names: Map<string, number>; items: Item[] }>();
  for (const item of allItems) {
    const seenHere = new Set<string>();
    for (const name of item.topics) {
      const slug = slugify(name);
      if (!slug || seenHere.has(slug)) continue;
      seenHere.add(slug);
      if (!bySlug.has(slug)) bySlug.set(slug, { names: new Map(), items: [] });
      const entry = bySlug.get(slug)!;
      entry.names.set(name, (entry.names.get(name) ?? 0) + 1);
      entry.items.push(item);
    }
  }
  return [...bySlug.entries()]
    .map(([slug, entry]) => ({
      slug,
      // Spellings that differ only by case or punctuation merge; show the most common one.
      name: [...entry.names.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0][0],
      items: entry.items,
    }))
    .sort((a, b) => b.items.length - a.items.length || a.name.localeCompare(b.name));
}

/** Topics sorted by item count, largest first. */
export const topics: Topic[] = buildTopics();

const topicBySlug = new Map(topics.map((t) => [t.slug, t]));

/** An item's topics as { slug, name }, one per slug, using the merged display name. */
export function topicsOf(item: Item): { slug: string; name: string }[] {
  const seen = new Set<string>();
  const out: { slug: string; name: string }[] = [];
  for (const raw of item.topics) {
    const slug = slugify(raw);
    if (!slug || seen.has(slug)) continue;
    seen.add(slug);
    out.push({ slug, name: topicBySlug.get(slug)?.name ?? raw });
  }
  return out;
}

// --------------------------------------------------------------- projects

function projectKey(item: Item): string {
  const first = item.sources.find((s) => s.url)?.url;
  if (!first) return `t:${item.title.toLowerCase()}`;
  const u = new URL(first);
  return `u:${u.hostname.replace(/^www\./, '')}${u.pathname.replace(/\/+$/, '')}${u.search}`.toLowerCase();
}

/** All `type: project` items, newest first, one entry per first-source URL. */
export const projects: Item[] = (() => {
  const seen = new Set<string>();
  return allItems.filter((item) => {
    if (item.type !== 'project') return false;
    const key = projectKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
})();

// ------------------------------------------------------------------ pulse

export const PULSE_EDITIONS = 10;

/**
 * The Hype from the most recent editions, grouped by edition. Editions from before The Hype existed show their
 * Social Pulse items instead.
 */
/** The past week's gap between attention and reporting (data/hype/gap.json, from pipeline/hypegap.py). */
export interface HypeGap {
  from: string;
  to: string;
  loud: HypeEntry[];
  quiet: { id: string; edition: string; title: string; outlets: string[] }[];
}
export const hypeGap: HypeGap | null = (() => {
  const g = obj(readJson(path.join(DATA_DIR, 'hype', 'gap.json')));
  if (!str(g.to)) return null;
  const quiet = arr(g.reported_quiet)
    .map((q) => obj(q))
    .map((q) => ({ id: str(q.id), edition: str(q.edition), title: str(q.title), outlets: strList(q.outlets) }))
    .filter((q) => q.id && q.title);
  return { from: str(g.from), to: str(g.to), loud: parseHype(g.loud_unreported).slice(0, 5), quiet: quiet.slice(0, 5) };
})();

export const pulse: { edition: Edition; hype: HypeEntry[]; items: Item[] }[] = editions
  .slice(0, PULSE_EDITIONS)
  .map((edition) => ({
    edition,
    hype: edition.hype,
    items: edition.hype.length ? [] : edition.items.filter((i) => i.type === 'pulse'),
  }))
  .filter((group) => group.hype.length > 0 || group.items.length > 0);

// ---------------------------------------------------------------- podcast

/** Editions with a playable episode, newest first. */
export const episodes: Edition[] = editions.filter((e) => e.podcast.status === 'ready' && e.podcast.audioUrl);
