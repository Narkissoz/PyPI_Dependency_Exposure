// Loading the files analysis/export_web.py writes into public/data/.
//
// Package record keys are short to keep the shards small:
//   n  name                 v  latest stable version      s  'complete' | 'incomplete' | 'unresolved'
//   d  dependency rows      dd direct dependents          td dependents at any depth
//   pr PageRank             r  [direct rank, any-depth rank, PageRank rank or null]
//   e  [own code, direct, deeper] exposure flags (complete releases only); not `x`, which the graph
//      libraries use for a node's position
//   a  advisories: [id, layer, via package, via version, CVSS or null, 1 if malicious report]
//   na distinct advisories  more  advisory rows left out of `a`
//   dp direct dependencies, by PageRank (first 40)          dpn  their number when more than 40
//   ub top dependents by PageRank (dd says how many there are)
//   t  exposure chains: [vulnerable package, its version, advisories, highest CVSS or null,
//      hops, 1 if complete]. The hops run from the package this release depends on directly down
//      to the vulnerable one, each [name, version this release resolves, 1 if that is the latest,
//      tier]. deps.dev does not record which package pulled another in, so the chain is inferred
//      (analysis/export_web.py, trace_parents), and the tier is the evidence a hop was chosen by
//      as the parent of the next one: 1 its version resolves the next hop's version, at a smaller
//      depth; 2 the same, at the same depth or deeper (the real path can be longer than the
//      shortest one deps.dev records); 3 its version was not downloaded, so that is unknown;
//      4 it resolves another version, and was picked by PageRank. The vulnerable package's own
//      hop is 1. A chain can be longer than the vulnerable package's depth; an incomplete one
//      could not be traced all the way up. Records from before the tiers have three-item hops.
//   tm chains left out of `t`
//   o  passes exposure on, split by the version of this package the exposed releases resolve
//      (counted along the inferred chains in `t`, so it rests on the same inference):
//      l  [releases exposed through the latest version, of which depend on it directly]
//      ol [the same through older versions]
//      tl, to  top of each group by PageRank
//      ov older versions that pass exposure on, most used first: [version, releases]

export type Layer = 'self' | 'direct' | 'deep';
export type AdvisoryRow = [id: string, layer: Layer, via: string, viaVersion: string, cvss: number | null, malicious: 0 | 1];

export interface PackageRecord {
  n: string;
  v: string;
  s: 'complete' | 'incomplete' | 'unresolved';
  d: number;
  dd?: number;
  td?: number;
  pr?: number;
  r?: [number, number, number | null];
  e?: [number, number, number];
  a?: AdvisoryRow[];
  na?: number;
  more?: number;
  dp?: string[];
  dpn?: number;
  ub?: string[];
  t?: TraceRow[];
  tm?: number;
  o?: { l: [number, number]; ol: [number, number]; tl: string[]; to: string[]; ov: [string, number][] };
}

/** Evidence for a hop as the parent of the next one; see `t` above. */
export type HopTier = 1 | 2 | 3 | 4;
export type Hop = [name: string, version: string, latest: 0 | 1, tier?: HopTier];
export type TraceRow = [affected: string, version: string, advisories: number, cvss: number | null,
  hops: Hop[], complete: 0 | 1];
/** A package is a "vulnerable package" in the drawing only if its own code has an advisory. */
export const ownAdvisory = (p: PackageRecord) => !!p.e?.[0];

export interface GraphData {
  nodes: PackageRecord[];
  links: { source: string; target: string }[];
}

const url = (path: string) => `${import.meta.env.BASE_URL}data/${path}`;

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(url(path));
  if (!response.ok) throw new Error(`${path}: ${response.status} ${response.statusText}`);
  return response.json() as Promise<T>;
}

export const loadGraph = () => getJson<GraphData>('graph.json');
export const loadNames = () => getJson<string[]>('names.json');

export const isExposed = (p: PackageRecord) => !!p.e && p.e.some(Boolean);

// ---- per-package lookup through prefix shards

let prefixes: Promise<string[]> | undefined;
const shards = new Map<string, Promise<PackageRecord[]>>();

/** The shard a name lives in: the longest shard prefix that the name starts with. */
async function shardFor(name: string) {
  prefixes ??= getJson<string[]>('packages/index.json');
  const best = (await prefixes).filter((p) => name.startsWith(p)).sort((a, b) => b.length - a.length)[0];
  return best;
}

// Windows cannot create files named like a device (con, aux, ...), so export_web.py adds an '@' to those.
const WINDOWS_RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/;
const shardFile = (prefix: string) => `${prefix || '_'}${WINDOWS_RESERVED.test(prefix) ? '@' : ''}.json`;

/** PyPI treats runs of '-', '_' and '.' alike and ignores case; deps.dev keeps lower-case names. */
export function normalize(name: string) {
  return name.trim().toLowerCase();
}

export async function lookup(rawName: string): Promise<PackageRecord | undefined> {
  const candidates = [normalize(rawName), normalize(rawName).replace(/[-_.]+/g, '-')];
  for (const name of candidates) {
    const prefix = await shardFor(name);
    if (prefix === undefined) continue;
    if (!shards.has(prefix)) shards.set(prefix, getJson<PackageRecord[]>(`packages/${shardFile(prefix)}`));
    const found = (await shards.get(prefix)!).find((p) => p.n === name);
    if (found) return found;
  }
  return undefined;
}
