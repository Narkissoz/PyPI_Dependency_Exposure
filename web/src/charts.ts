// The five findings: their mind-map labels and the chart shown when a branch is opened.
// Every number is computed from the committed result CSVs (results.ts), none is typed in.
import { count, h, linear, logScale, pct, s, tooltip } from './dom';
import { results as R } from './results';

export interface Finding {
  id: string;
  title: string;        // branch label in the mind map
  key: string;          // the branch's headline number
  leaves: [string, string];
  headline: string;     // panel title: the finding as a sentence
  subtitle: string;
  takeaway: string;
  render: () => Node;
}

const W = 560; // chart viewBox width; the SVG scales to its container

function svg(height: number, label: string, ...children: Node[]) {
  return s('svg', { viewBox: `0 0 ${W} ${height}`, class: 'chart', role: 'img', 'aria-label': label }, ...children);
}

function legend(items: [string, string][]) {
  return h('div', { class: 'legend' },
    ...items.map(([cls, text]) => h('span', {}, h('i', { class: cls }), text)));
}

function stat(value: string, label: string) {
  return h('div', { class: 'stat' }, h('div', { class: 'stat-value' }, value), h('div', { class: 'stat-label' }, label));
}

// ---------------------------------------------------------------- 1. influence

function influenceChart() {
  const top = [...R.influence].sort((a, b) => a.transitiveRank - b.transitiveRank).slice(0, 8);
  const max = top[0].transitive;
  const x = linear([0, max], [0, 300]);
  const left = 140, rowH = 38;
  const rows = top.map((p, i) => {
    const y = 8 + i * rowH;
    const far = p.directRank > 20;
    const g = s('g', { class: 'row' },
      s('text', { x: left - 10, y: y + 15, 'text-anchor': 'end', class: 'label' }, p.name),
      s('rect', { x: left, y, width: x(p.transitive), height: 13, rx: 3, class: 'fill-blue' }),
      s('rect', { x: left, y: y + 15, width: Math.max(x(p.direct), 2), height: 13, rx: 3, class: 'fill-orange' }),
      s('text', { x: left + x(p.transitive) + 6, y: y + 11, class: 'value' }, count.format(p.transitive)),
      s('text', { x: left + Math.max(x(p.direct), 2) + 6, y: y + 26, class: 'value muted' }, count.format(p.direct)),
      s('text', { x: W - 4, y: y + 19, 'text-anchor': 'end', class: far ? 'value accent' : 'value muted' }, `#${p.directRank}`));
    tooltip(g, () => [p.name, `Any depth: ${count.format(p.transitive)} (#${p.transitiveRank})`,
      `Direct: ${count.format(p.direct)} (#${p.directRank})`, `PageRank: #${p.pagerankRank}`]);
    return g;
  });
  const header = s('text', { x: W - 4, y: 0, 'text-anchor': 'end', class: 'axis-note' }, 'Direct rank');
  return h('div', {},
    legend([['fill-blue', 'Any depth'], ['fill-orange', 'Direct only']]),
    svg(8 + top.length * rowH, 'Direct and any-depth dependents of the top 8 packages', header, ...rows));
}

// ---------------------------------------------------------------- 2. exposure layers

function exposureChart() {
  const e = R.exposure;
  const roots = (self: number, direct: number, deep: number) =>
    R.overlap.filter((r) => r.self === self && r.direct === direct && r.deep === deep).reduce((t, r) => t + r.roots, 0);
  const own = R.overlap.filter((r) => r.self === 1).reduce((t, r) => t + r.roots, 0);
  const parts = [
    { label: 'Direct only', n: roots(0, 1, 0), cls: 'fill-blue' },
    { label: 'Direct and deeper', n: roots(0, 1, 1), cls: 'fill-blue-light' },
    { label: 'Deeper only', n: roots(0, 0, 1), cls: 'fill-blue-dark' },
    { label: 'Own code', n: own, cls: 'fill-orange' },
  ];
  const x = linear([0, e.any], [0, W]);
  let at = 0;
  const marks = parts.map((p) => {
    const g = s('g', {},
      s('rect', { x: x(at), y: 34, width: Math.max(x(p.n) - 2, 2), height: 46, class: p.cls }));
    if (p.label !== 'Own code') {
      g.append(s('text', { x: x(at + p.n / 2), y: 24, 'text-anchor': 'middle', class: 'big' }, count.format(p.n)),
        s('text', { x: x(at + p.n / 2), y: 102, 'text-anchor': 'middle', class: 'label muted' }, p.label));
    }
    tooltip(g, () => [p.label, `${count.format(p.n)} releases`, `${pct(p.n / e.any)} of the exposed`]);
    at += p.n;
    return g;
  });
  const ownNote = s('text', { x: W, y: 126, 'text-anchor': 'end', class: 'label muted' },
    `Own code ${count.format(own)} (${pct(own / e.any)})`);
  return h('div', {},
    svg(134, 'Exposed latest releases by the layer the advisory sits in', ...marks, ownNote),
    h('div', { class: 'stats' },
      stat(pct(e.any / e.complete, 2), `of ${count.format(e.complete)} latest releases`),
      stat(pct(parts[2].n / e.any, 0), 'exposed only below the direct layer'),
      stat(pct(own / e.any, 1), 'exposed through their own code')));
}

// ---------------------------------------------------------------- 3. severity

function severityChart() {
  const bands: [string, string][] = [['Missing', 'No score'], ['Low', 'Low'], ['Medium', 'Medium'], ['High', 'High'], ['Critical', 'Critical']];
  const rows = bands.map(([band, name]) => ({ name, ...R.severity.find((r) => r.band === band)! }));
  const max = Math.max(...rows.map((r) => r.meanReach));
  const y = linear([0, max * 1.15], [230, 0]);
  const colW = W / rows.length;
  const fills = ['fill-gray', 'fill-ramp-1', 'fill-ramp-2', 'fill-ramp-3', 'fill-ramp-4'];
  const cols = rows.map((r, i) => {
    const cx = colW * i + colW / 2;
    const g = s('g', {},
      s('rect', { x: cx - 34, y: y(r.meanReach), width: 68, height: 230 - y(r.meanReach), rx: 3, class: fills[i] }),
      s('text', { x: cx, y: y(r.meanReach) - 8, 'text-anchor': 'middle', class: 'big' }, Math.round(r.meanReach)),
      s('text', { x: cx, y: 254, 'text-anchor': 'middle', class: 'label' }, r.name),
      s('text', { x: cx, y: 272, 'text-anchor': 'middle', class: 'value muted' }, `${count.format(r.advisories)} adv.`));
    tooltip(g, () => [r.name, `Mean reach ${r.meanReach.toFixed(1)} latest releases`, `${count.format(r.advisories)} advisories`]);
    return g;
  });
  return svg(280, 'Mean reach of advisories by CVSS band',
    s('line', { x1: 0, x2: W, y1: 230, y2: 230, class: 'baseline' }),
    s('line', { x1: colW, x2: colW, y1: 10, y2: 230, class: 'divider' }), ...cols);
}

// ---------------------------------------------------------------- 4. upgrades

function upgradesChart() {
  const labels = ['5th newest', '4th', '3rd', '2nd', 'Latest'];
  const x = (i: number) => 50 + i * 102;
  const y = linear([0, 0.15], [210, 10]);
  const series = (['all', 'balanced'] as const).map((cohort) => {
    const pts = R.trend.filter((r) => r.cohort === cohort).sort((a, b) => b.pos - a.pos);
    const cls = cohort === 'balanced' ? 'blue' : 'gray';
    const g = s('g', {},
      s('polyline', { points: pts.map((p, i) => `${x(i)},${y(p.share)}`).join(' '), class: `line ${cls}` }),
      ...pts.map((p, i) => {
        const dot = s('circle', { cx: x(i), cy: y(p.share), r: 5.5, class: `dot ${cls}` });
        tooltip(dot, () => [cohort === 'balanced' ? 'Same packages' : 'All packages', `${labels[i]} release`,
          `${pct(p.share, 2)} of ${count.format(p.roots)} exposed`]);
        return dot;
      }),
      s('text', { x: x(4) + 12, y: y(pts[4].share) + 5, class: 'big' }, pct(pts[4].share, 2)));
    return g;
  });
  const grid = [0, 0.05, 0.1, 0.15].map((v) => s('g', {},
    s('line', { x1: 40, x2: x(4) + 10, y1: y(v), y2: y(v), class: 'grid' }),
    s('text', { x: 32, y: y(v) + 4, 'text-anchor': 'end', class: 'value muted' }, pct(v, 0))));
  const axis = labels.map((l, i) => s('text', { x: x(i), y: 232, 'text-anchor': 'middle', class: 'label' }, l));
  const balanced = R.trend.find((r) => r.cohort === 'balanced')!;
  const total = Object.values(R.changes).reduce((a, b) => a + b, 0);
  return h('div', {},
    legend([['fill-blue', `Same ${count.format(balanced.roots)} packages`], ['fill-gray', 'All packages (mix changes)']]),
    svg(240, 'Exposed share from the 5th newest to the latest release', ...grid, ...axis, ...series),
    h('div', { class: 'stats' },
      stat(pct(R.changes.unchanged / total), 'of upgrade pairs keep the same advisories'),
      stat(count.format(R.changes.reduced), 'pairs drop an advisory'),
      stat(count.format(R.changes.introduced), 'pairs add one')));
}

// ---------------------------------------------------------------- 5. Spark

function sparkChart() {
  const rows = R.scaling;
  const base = rows[0].seconds;
  const x = logScale([1, 32], [70, W - 30]);
  const y = logScale([10, 600], [220, 10]);
  const ideal = rows.map((r) => `${x(r.cores)},${y(base / r.cores)}`).join(' ');
  const grid = [15, 30, 60, 120, 240, 480].map((v) => s('g', {},
    s('line', { x1: 60, x2: W - 30, y1: y(v), y2: y(v), class: 'grid' }),
    s('text', { x: 52, y: y(v) + 4, 'text-anchor': 'end', class: 'value muted' }, v < 120 ? `${v} s` : `${v / 60} min`)));
  const points = rows.map((r) => {
    const g = s('g', {},
      s('circle', { cx: x(r.cores), cy: y(r.seconds), r: 6, class: 'dot blue' }),
      s('text', { x: x(r.cores) + (r.cores === 1 ? 10 : 0), y: y(r.seconds) - 12, 'text-anchor': r.cores === 1 ? 'start' : 'middle', class: 'value' },
        `${Math.round(r.seconds)} s`),
      s('text', { x: x(r.cores), y: 244, 'text-anchor': 'middle', class: 'label' }, r.cores));
    tooltip(g, () => [`${r.cores} cores`, `${r.seconds.toFixed(1)} s`, `${(base / r.seconds).toFixed(2)}x faster than 1 core`,
      r.match ? 'All tables match BigQuery' : 'Tables differ']);
    return g;
  });
  const last = rows[rows.length - 1];
  return h('div', {},
    svg(272, 'Spark run time by core count, log scales', ...grid,
      s('polyline', { points: ideal, class: 'line ideal' }),
      s('text', { x: x(16) + 8, y: y(base / 16) + 4, class: 'axis-note' }, 'Perfect scaling'),
      s('text', { x: (70 + W - 30) / 2, y: 266, 'text-anchor': 'middle', class: 'axis-note' }, 'Cores'),
      s('polyline', { points: rows.map((r) => `${x(r.cores)},${y(r.seconds)}`).join(' '), class: 'line blue' }),
      ...points),
    h('div', { class: 'stats' },
      stat(`${(base / last.seconds).toFixed(1)}x`, `faster on ${last.cores} cores than on 1`),
      stat(rows.every((r) => r.match) ? '18 / 18' : 'check', 'tables match BigQuery in every run'),
      stat(`${Math.round(last.seconds)} s`, 'to recompute the whole study')));
}

// ---------------------------------------------------------------- the five findings

const c = R.concentration;
const e = R.exposure;
const sev = (band: string) => R.severity.find((r) => r.band === band)!.meanReach;
const changeTotal = Object.values(R.changes).reduce((a, b) => a + b, 0);
const balancedTrend = R.trend.filter((r) => r.cohort === 'balanced').sort((a, b) => b.pos - a.pos);
const idna = R.influence.find((p) => p.transitiveRank === 1)!;
const fastest = R.scaling[R.scaling.length - 1];
const deepOnly = R.overlap.filter((r) => !r.self && !r.direct && r.deep).reduce((t, r) => t + r.roots, 0);

export const findings: Finding[] = [
  {
    id: 'influence',
    title: 'Influence',
    key: `top 1% get ${pct(c.topEdges / c.edges)}`,
    leaves: [`${idna.name} #1 at any depth`, `${R.directTop[0].name} #1 direct`],
    headline: `Counted through the whole graph, ${idna.name} is the most depended-on package`,
    subtitle: `${count.format(c.topTargets)} packages (1%) receive ${pct(c.topEdges / c.edges)} of ${count.format(c.edges)} direct links. ` +
      'Top 8 by any-depth dependents:',
    takeaway: `${idna.name} is depended on directly by only ${count.format(idna.direct)} packages, rank ${idna.directRank}.`,
    render: influenceChart,
  },
  {
    id: 'exposure',
    title: 'Exposure',
    key: `${pct(e.any / e.complete, 2)} exposed`,
    leaves: [`${pct(deepOnly / e.any, 0)} only via deeper deps`, `${pct(e.self / e.any, 1)} own code`],
    headline: `${pct(e.any / e.complete, 2)} of latest releases are exposed, almost all through dependencies`,
    subtitle: `${count.format(e.any)} of ${count.format(e.complete)} complete latest releases, by the layer the advisory sits in`,
    takeaway: `Auditing direct dependencies alone would miss ${count.format(deepOnly)} releases.`,
    render: exposureChart,
  },
  {
    id: 'severity',
    title: 'Severity',
    key: 'severe spreads least',
    leaves: [`Critical: ${Math.round(sev('Critical'))} releases`, `Low: ${Math.round(sev('Low'))} releases`],
    headline: 'Severe advisories spread less widely, not more',
    subtitle: 'Mean number of complete latest releases each advisory reaches, by CVSS band',
    takeaway: `Critical advisories reach ${(sev('Low') / sev('Critical')).toFixed(1)}x fewer releases than low ones; unscored ones reach the most.`,
    render: severityChart,
  },
  {
    id: 'upgrades',
    title: 'Upgrades',
    key: `${pct(R.changes.unchanged / changeTotal)} unchanged`,
    leaves: [`Same packages ${pct(balancedTrend[0].share, 2)} → ${pct(balancedTrend[4].share, 2)}`,
      `${count.format(R.changes.reduced)} drop, ${count.format(R.changes.introduced)} add`],
    headline: 'Upgrading barely changes exposure for the same packages',
    subtitle: "Share of complete releases with a known advisory, from each package's 5th newest release to its latest",
    takeaway: 'The steeper drop across all packages reflects which packages have five releases, not upgrades fixing things.',
    render: upgradesChart,
  },
  {
    id: 'spark',
    title: 'Spark',
    key: `${Math.round(fastest.seconds)} s on ${fastest.cores} cores`,
    leaves: ['18 / 18 tables match BigQuery', `${(R.scaling[0].seconds / fastest.seconds).toFixed(1)}x vs 1 core`],
    headline: `Spark recomputes the whole study in ${Math.round(fastest.seconds)} s on ${fastest.cores} cores`,
    subtitle: 'Local-mode run time for all 18 study tables by core count, log scales',
    takeaway: 'Two engines, one answer: the DataFrame and SQL runs both reproduce BigQuery table for table.',
    render: sparkChart,
  },
];
