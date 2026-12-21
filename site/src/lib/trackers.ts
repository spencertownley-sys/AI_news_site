/**
 * Data for the Trackers page. Reads data/trackers/ (written by pipeline/trackers.py from Epoch AI's public
 * datasets, CC BY 4.0). Everything here is rendered as escaped text.
 */
import fs from 'node:fs';
import path from 'node:path';
import { DATA_DIR } from './data';

export interface Coverage {
  id: string;
  edition: string;
  title: string;
}
export interface ModelRelease {
  date: string;
  model: string;
  org: string;
  access: string;
  computeFlop: number | null;
  frontier: boolean;
  link: string;
  coverage: Coverage[];
}
export interface FundingRound {
  date: string;
  company: string;
  status: string;
  equity: number | null;
  debt: number | null;
  valuation: number | null;
  source: string;
}
export interface Revenue {
  company: string;
  date: string;
  revenue: number;
  source: string;
}
export interface Facility {
  lat: number;
  lon: number;
  name: string;
  source?: string;
  mw?: number | null;
  operator?: string;
  kind?: string;
}
export interface MapSite {
  name: string;
  owner: string;
  country: string;
  state: string;
  h100e: number;
  powerMw: number | null;
  lat: number | null;
  lon: number | null;
  precise?: boolean;
}
export interface DataCenter extends MapSite {
  users: string;
  capexBusd: number | null;
  chips: string;
  energy: string;
  waterMgd: number | null;
  nearbyPower: Facility[];
  nearbyWater: Facility[];
}

type Rec = Record<string, unknown>;
const read = (file: string): Rec => {
  try {
    return JSON.parse(fs.readFileSync(path.join(DATA_DIR, 'trackers', file), 'utf8'));
  } catch {
    return {};
  }
};
const s = (v: unknown) => (typeof v === 'string' ? v : '');
const n = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const list = (v: unknown) => (Array.isArray(v) ? (v as Rec[]) : []);
const httpUrl = (v: unknown) => (/^https?:\/\//.test(s(v)) ? s(v) : '');

const m = read('models.json');
const f = read('funding.json');
const d = read('datacenters.json');

export const updated = s(m.updated) || s(f.updated) || s(d.updated);

export const releases: ModelRelease[] = list(m.models)
  .map((r) => ({
    date: s(r.date),
    model: s(r.model),
    org: s(r.org),
    access: s(r.access),
    computeFlop: n(r.compute_flop),
    frontier: r.frontier === true,
    link: httpUrl(r.link),
    coverage: list(r.coverage)
      .map((c) => ({ id: s(c.id), edition: s(c.edition), title: s(c.title) }))
      .filter((c) => c.id && c.edition),
  }))
  .filter((r) => r.date && r.model);

export const rounds: FundingRound[] = list(f.rounds)
  .map((r) => ({
    date: s(r.date),
    company: s(r.company),
    status: s(r.status),
    equity: n(r.equity),
    debt: n(r.debt),
    valuation: n(r.valuation),
    source: httpUrl(r.source),
  }))
  .filter((r) => r.date && r.company);

export const revenue: Revenue[] = list(f.revenue)
  .map((r) => ({ company: s(r.company), date: s(r.date), revenue: n(r.revenue) ?? 0, source: httpUrl(r.source) }))
  .filter((r) => r.company && r.revenue > 0);

const facilities = (v: unknown): Facility[] =>
  list(v)
    .map((f) => ({ lat: n(f.lat) ?? NaN, lon: n(f.lon) ?? NaN, name: s(f.name), source: s(f.source), mw: n(f.mw), operator: s(f.operator), kind: s(f.kind) }))
    .filter((f) => Number.isFinite(f.lat) && Number.isFinite(f.lon));
const site = (r: Rec): MapSite => ({
  name: s(r.name),
  owner: s(r.owner),
  country: s(r.country),
  state: s(r.state),
  h100e: n(r.h100e) ?? 0,
  powerMw: n(r.power_mw),
  lat: n(r.lat),
  lon: n(r.lon),
  precise: r.precise !== false,
});
export const dataCenters: DataCenter[] = list(d.datacenters)
  .map((r) => ({
    ...site(r),
    users: s(r.users),
    capexBusd: n(r.capex_busd),
    chips: s(r.chips),
    energy: s(r.energy),
    waterMgd: n(r.water_mgd),
    nearbyPower: facilities(r.nearby_power),
    nearbyWater: facilities(r.nearby_water),
  }))
  .filter((r) => r.name && r.h100e > 0);
export const otherSites: MapSite[] = list(d.others).map(site).filter((r) => r.name && r.lat != null);
export const infraRadiusKm = n(d.infra_radius_km) ?? 30;
export const dataCenterCount = n(d.count) ?? dataCenters.length;

/** $1.5T, $91.6B, $500M */
export function money(v: number | null): string {
  if (v == null) return '–';
  const units: [number, string][] = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M']];
  for (const [u, l] of units) if (Math.abs(v) >= u) return `$${trim(v / u)}${l}`;
  return `$${Math.round(v).toLocaleString('en-US')}`;
}
const trim = (x: number) => (x >= 100 ? Math.round(x).toString() : x.toFixed(1).replace(/\.0$/, ''));

/** 4.3 × 10²⁴ FLOP */
export function flop(v: number | null): string {
  if (v == null) return '';
  const e = Math.floor(Math.log10(v));
  const sup = String(e).replace(/\d/g, (c) => '⁰¹²³⁴⁵⁶⁷⁸⁹'[Number(c)]);
  return `${(v / 10 ** e).toFixed(1)} × 10${sup}`;
}

/** "Open weights (restricted use)" -> "Open weights, restricted" */
export function access(v: string): string {
  const a = v.toLowerCase();
  if (a.startsWith('open weights (unrestricted')) return 'Open weights';
  if (a.startsWith('open weights')) return 'Open weights, restricted use';
  if (a.includes('api')) return 'API';
  if (a.includes('hosted')) return 'Hosted product';
  if (a.includes('unreleased')) return 'Not released';
  return v;
}

export const compact = (x: number) =>
  x >= 1e6 ? `${(x / 1e6).toFixed(2)}M` : x >= 1e3 ? `${Math.round(x / 1e3)}k` : String(Math.round(x));
