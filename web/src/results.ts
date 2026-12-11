// The committed study results (../results/*.csv), bundled into the site at build time.
//
// `?raw` is a Vite import suffix: the file's text becomes a string constant, so the findings need
// no export step and always match the CSVs in the repository.
import q1ConcentrationCsv from '../../results/q1_concentration.csv?raw';
import q1TopCsv from '../../results/q1_top.csv?raw';
import q2ExposureCsv from '../../results/q2_exposure.csv?raw';
import q2OverlapCsv from '../../results/q2_overlap.csv?raw';
import q4ChangesCsv from '../../results/q4_changes.csv?raw';
import q4ProfilesCsv from '../../results/q4_profiles.csv?raw';
import severityCsv from '../../results/severity.csv?raw';
import influenceTopCsv from '../../results/extended/influence_top.csv?raw';
import trendExposureCsv from '../../results/extended/trend_exposure.csv?raw';
import scalingCsv from '../../results/benchmark/scaling.csv?raw';

type Row = Record<string, string>;

/** Parse a simple CSV (no quoted fields, which holds for these tables) into rows keyed by header. */
function parse(text: string): Row[] {
  const [header, ...lines] = text.trim().split(/\r?\n/);
  const keys = header.split(',');
  return lines.map((line) => {
    const cells = line.split(',');
    return Object.fromEntries(keys.map((k, i) => [k, cells[i] ?? '']));
  });
}

const num = (v: string) => Number(v);

const concentration = parse(q1ConcentrationCsv)[0];
const exposure = parse(q2ExposureCsv)[0];

export const results = {
  concentration: {
    targets: num(concentration.targets),
    edges: num(concentration.edges),
    topTargets: num(concentration.top_targets),
    topEdges: num(concentration.top_edges),
  },
  directTop: parse(q1TopCsv).map((r) => ({ name: r.name, dependents: num(r.dependents), rank: num(r.degree_rank) })),
  influence: parse(influenceTopCsv).map((r) => ({
    name: r.name,
    direct: num(r.dependents),
    transitive: num(r.transitive_dependents),
    directRank: num(r.direct_rank),
    transitiveRank: num(r.transitive_rank),
    pagerankRank: num(r.pagerank_rank),
  })),
  exposure: {
    complete: num(exposure.denominator),
    self: num(exposure.root_self),
    direct: num(exposure.direct),
    deep: num(exposure.deep),
    any: num(exposure.any_layer),
  },
  overlap: parse(q2OverlapCsv).map((r) => ({
    self: num(r.self_hit), direct: num(r.direct_hit), deep: num(r.deep_hit), roots: num(r.roots),
  })),
  // Kept as text: "None" is a CVSS band here, not a missing value.
  severity: parse(severityCsv).map((r) => ({ band: r.severity, advisories: num(r.advisories), meanReach: num(r.mean_reach) })),
  changes: Object.fromEntries(parse(q4ChangesCsv).map((r) => [r.change_class, num(r.pairs)])) as Record<string, number>,
  profiles: parse(q4ProfilesCsv).map((r) => ({ band: r.previous_dependencies, change: r.change_class, pairs: num(r.pairs) })),
  trend: parse(trendExposureCsv).map((r) => ({
    cohort: r.cohort, pos: num(r.pos), roots: num(r.roots), share: num(r.exposed_share),
  })),
  scaling: parse(scalingCsv).map((r) => ({ cores: num(r.cores), seconds: num(r.spark_seconds), match: r.tables_match === 'True' })),
};
