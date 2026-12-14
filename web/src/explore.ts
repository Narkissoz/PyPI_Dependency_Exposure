// The Explore view: the dependency graph of the top packages by PageRank (2D or 3D) and a lookup
// panel for any PyPI package.
//
// force-graph and 3d-force-graph simulate the layout themselves: we hand them nodes and links,
// tell them how to size and colour a node, and react to clicks. Both libraries write positions
// (x, y, z, vx, ...) into the node objects, so each mode gets its own fresh copies.
//
// Selecting a package adds what the graph does not already show: the package itself, its direct
// dependencies and top dependents, the chain each of its vulnerable dependencies is reached
// through, and the packages its exposure passes on to. Those extra nodes are placed next to what
// they link to while the rest of the graph stays pinned, and they go away with the selection.
import ForceGraph from 'force-graph';
// Only the type is imported here; the 3D library (with three.js, ~1 MB) is loaded when 3D is first chosen.
import type { ForceGraph3DInstance } from '3d-force-graph';
type ForceGraph3DClass = typeof import('3d-force-graph').default;
import { count, h } from './dom';
import { clusterColor, HUES, loadGraphClusters, OTHER } from './clusters';
import { isExposed, loadGraph, loadNames, lookup, ownAdvisory, type Hop, type Layer, type PackageRecord } from './data';

type GNode = PackageRecord & { id: string; x?: number; y?: number; z?: number; fx?: number; fy?: number; fz?: number };
// `extra`: added for the selected package. `virtual`: not a dependency edge but "passes exposure on to".
type PlainLink = { source: string; target: string; extra?: boolean; virtual?: boolean };
type GLink = { source: string | GNode; target: string | GNode; extra?: boolean; virtual?: boolean };
type GraphData = { nodes: GNode[]; links: GLink[] };

const COLORS = { blue: '#257de0', orange: '#f47230', peach: '#f9b48e', gray: '#b4b4b4', focus: '#0f4a96' };
const LAYER_NAMES: Record<Layer, string> = { self: 'Own code', direct: 'Direct dependency', deep: 'Deeper dependency' };
const plural = (n: number, one: string, many: string) => `${count.format(n)} ${n === 1 ? one : many}`;
// How many top packages by PageRank get a label in 2D, by zoom relative to the whole-graph view.
// Labels that would overlap are still skipped, so a crowded area shows fewer.
const LABEL_STEPS: [zoom: number, top: number][] = [[5, Infinity], [2.5, 300], [1.4, 100], [0, 30]];
const labelLimit = (relativeZoom: number) => LABEL_STEPS.find(([z]) => relativeZoom >= z)![1];

const endId = (end: string | GNode) => (typeof end === 'string' ? end : end.id);
const linkKey = (source: string, target: string) => `${source}>${target}`;
const rank = (n: PackageRecord) => n.r?.[2] ?? Infinity;
/**
 * Node fill. Orange where an advisory sits in the package's own code, light orange where it is
 * exposed only through a dependency. Otherwise the 300 most central packages by PageRank are blue
 * (darker for the top 20 and top 100) and the rest gray-blue; `lit` (linked to the hovered or selected
 * package) turns those blue too. Packages whose graph is incomplete are neutral gray.
 */
const nodeColor = (n: PackageRecord, lit = false) => n.s !== 'complete' ? COLORS.gray : ownAdvisory(n) ? COLORS.orange
  : isExposed(n) ? COLORS.peach
  : rank(n) <= 20 ? '#0f4a96' : rank(n) <= 100 || lit ? '#2370cd' : rank(n) <= 300 ? '#7fb3ee' : '#c3cedc';
/** A link into a package with an advisory in its own code: where exposure starts spreading. */
const intoVulnerable = (l: GLink) => typeof l.target !== 'string' && ownAdvisory(l.target);
const nodeSize = (n: PackageRecord) => 1 + (n.td ?? 0) / 4000;

/**
 * Hover text for a node. The graph libraries take an HTML string here (an element gets serialised
 * into a stray <body>), so it is built as a string; package names are only [a-z0-9._-].
 */
function tooltipHtml(n: PackageRecord) {
  const status = n.s !== 'complete' ? 'graph incomplete' : ownAdvisory(n) ? 'advisory in its own code'
    : isExposed(n) ? 'exposed through a dependency' : 'no known advisory';
  return `<strong>${n.n}</strong>${count.format(n.td ?? 0)} dependents at any depth<br>${status}`;
}

/** The nodes in the biggest group of packages that are linked to one another. */
function largestComponent(nodes: PackageRecord[], links: { source: string; target: string }[]) {
  const next = new Map<string, string[]>();
  for (const { source, target } of links) {
    (next.get(source) ?? next.set(source, []).get(source)!).push(target);
    (next.get(target) ?? next.set(target, []).get(target)!).push(source);
  }
  const seen = new Set<string>();
  let best: Set<string> = new Set();
  for (const start of nodes) {
    if (seen.has(start.n)) continue;
    const group = new Set([start.n]);
    const stack = [start.n];
    while (stack.length) {
      for (const id of next.get(stack.pop()!) ?? []) {
        if (!group.has(id)) { group.add(id); stack.push(id); }
      }
    }
    group.forEach((id) => seen.add(id));
    if (group.size > best.size) best = group;
  }
  return nodes.filter((n) => best.has(n.n));
}

export async function mountExplore(root: HTMLElement, initial: string | undefined, onSelect: (name: string | null) => void) {
  const stage = h('div', { class: 'graph-stage' });
  const modeButtons = (['2D', '3D'] as const).map((m) => h('button', { type: 'button', 'data-mode': m }, m));
  const resetButton = h('button', { type: 'button', class: 'reset-view', title: 'Back to the whole graph, upright' }, 'Reset view');
  type Colour = 'exposure' | 'cluster';
  const colourButtons = ([['exposure', 'Exposure'], ['cluster', 'Cluster']] as const).map(([value, label]) =>
    h('button', { type: 'button', 'data-colour': value }, label));
  // The cluster legend is filled in once the cluster names have loaded.
  const clusterLegend = h('div', { class: 'legend', hidden: '' });
  const toolbar = h('div', { class: 'graph-toolbar' },
    h('div', { class: 'toolbar-row' },
      h('div', { class: 'segmented', role: 'group', 'aria-label': 'Graph mode' }, ...modeButtons),
      h('div', { class: 'segmented', role: 'group', 'aria-label': 'Colour by' }, ...colourButtons),
      resetButton),
    clusterLegend,
    h('div', { class: 'legend exposure-legend' },
      h('span', {}, h('i', { class: 'fill-orange' }), 'Advisory in own code'),
      h('span', {}, h('i', { class: 'fill-peach' }), 'Exposed through a dependency'),
      h('span', {}, h('i', { class: 'fill-blue' }), h('i', { class: 'fill-slate' }), 'No known advisory (blue: top 300 by PageRank)'),
      h('span', {}, h('i', { class: 'fill-gray' }), 'Graph incomplete')),
    h('div', { class: 'graph-note' }, 'Arrow: points to the package depended on', h('br', {}),
      'Size: dependents at any depth · hover a package to light up its links', h('br', {}),
      h('span', { class: 'exposure-only' }, 'Orange link: into a package with an advisory', h('br', {})),
      h('span', { class: 'cluster-only', hidden: '' }, 'Link in a cluster colour: both ends in that cluster', h('br', {})),
      'Selected: orange path to its vulnerable dependencies; packages', h('br', {}),
      'it passes exposure on to (light, dashed: through an older version)'));
  const panel = h('aside', { class: 'panel lookup' });
  root.replaceChildren(h('div', { class: 'explore-layout' }, h('div', { class: 'graph-wrap' }, stage, toolbar), panel));

  const [graph, names, clusters] = await Promise.all([loadGraph(), loadNames(),
    // The clusters come from the ecosystem map; without them the graph just has no Cluster colours.
    loadGraphClusters().catch(() => undefined)]);
  const records = new Map(graph.nodes.map((n) => [n.n, n]));   // includes packages left out below
  // Keep the largest connected group. Packages with no link to another top package (colorama,
  // redis, ...) and the few pairs and triples off on their own would only drift to the edges and make
  // zoom-to-fit shrink the main graph. Selecting one of them still adds it with its neighbours.
  graph.nodes = largestComponent(graph.nodes, graph.links);
  const byName = new Map(graph.nodes.map((n) => [n.n, n]));
  graph.links = graph.links.filter((l) => byName.has(l.source) && byName.has(l.target));
  const baseLinks = new Set(graph.links.map((l) => linkKey(l.source, l.target)));

  // ---- what the selection adds and highlights

  let selected: string | null = null;
  let hovered: string | null = null;
  let highlight = new Set<string>();    // drawn at full strength while a package is selected
  let traceNodes = new Set<string>();   // on a path from the selected package to a vulnerable one
  let traceLinks = new Set<string>();
  let spread = new Set<string>();       // packages exposed through the selected package's latest version
  let spreadOld = new Set<string>();    // ... through an older version of it that they resolve
  let extra: { nodes: PackageRecord[]; links: PlainLink[] } = { nodes: [], links: [] };

  const dimmed = (id: string) => !!selected && !highlight.has(id);

  // ---- colour by exposure (the default) or by ecosystem cluster

  let colour: Colour = 'exposure';
  const clusterOf = (id: string) => clusters?.of.get(id);
  /** In Cluster colours a package with an advisory keeps an orange ring, so exposure stays visible. */
  const fillOf = (n: PackageRecord, isLit: boolean) => colour === 'cluster' ? clusterColor(clusterOf(n.n)) : nodeColor(n, isLit);
  const ringOf = (n: PackageRecord) => colour === 'cluster'
    ? (ownAdvisory(n) ? 'rgba(244,114,48,0.85)' : isExposed(n) ? 'rgba(244,114,48,0.45)' : null)
    : (ownAdvisory(n) ? 'rgba(244,114,48,0.4)' : null);
  /** three.js reads colours without alpha: rgba(r,g,b,a) becomes rgb(r,g,b). */
  const solid = (c: string) => c.replace(/^rgba\((\d+),\s*(\d+),\s*(\d+),[^)]*\)$/, 'rgb($1,$2,$3)');
  /** Colour of an unhighlighted link: inside one cluster it takes that cluster's colour faintly. */
  function plainLinkColour(l: GLink, alpha: number) {
    if (colour === 'exposure') return intoVulnerable(l) ? `rgba(244,114,48,${alpha + 0.15})` : `rgba(138,155,179,${alpha})`;
    const a = clusterOf(endId(l.source)), b = clusterOf(endId(l.target));
    if (a === undefined || a !== b || a >= HUES.length) return `rgba(138,155,179,${alpha * 0.7})`;
    const [r, g, bl] = [1, 3, 5].map((i) => parseInt(HUES[a].slice(i, i + 2), 16));
    return `rgba(${r},${g},${bl},${alpha + 0.1})`;
  }
  // With nothing selected, hovering a package lights up its links and the packages they reach.
  const linkedTo = new Map<string, Set<string>>();
  for (const { source, target } of graph.links) {
    (linkedTo.get(source) ?? linkedTo.set(source, new Set()).get(source)!).add(target);
    (linkedTo.get(target) ?? linkedTo.set(target, new Set()).get(target)!).add(source);
  }
  const lit = (id: string) => selected ? highlight.has(id)
    : !!hovered && (id === hovered || !!linkedTo.get(hovered)?.has(id));
  type LinkKind = 'trace' | 'spread' | 'spreadOld' | 'active' | 'plain';
  function linkKind(l: GLink): LinkKind {
    const s = endId(l.source), t = endId(l.target);
    if (!selected) return hovered && (s === hovered || t === hovered) ? 'active' : 'plain';
    if (traceLinks.has(linkKey(s, t))) return 'trace';
    if (t === selected && spread.has(s)) return 'spread';
    if (t === selected && spreadOld.has(s)) return 'spreadOld';
    // Only links to packages the selection shows: requests alone has hundreds of dependents drawn.
    return (s === selected && highlight.has(t)) || (t === selected && highlight.has(s)) ? 'active' : 'plain';
  }

  /**
   * The graph to draw: the default nodes and links plus the selection's extras. Given the data on
   * screen, it keeps the node objects (and so the positions) it already has and puts each new node
   * at the middle of the placed nodes it links to, so the layout only has to settle the new ones.
   */
  function merged(current?: GraphData): GraphData {
    const wanted = new Set(extra.nodes.map((r) => r.n));
    const nodes = current
      ? current.nodes.filter((n) => byName.has(n.id) || wanted.has(n.id))
      : graph.nodes.map((n): GNode => ({ ...n, id: n.n }));
    const placed = new Map(nodes.map((n) => [n.id, n]));
    // The selected package first, so its neighbours can be placed around it.
    for (const r of [...extra.nodes].sort((a, b) => Number(b.n === selected) - Number(a.n === selected))) {
      if (placed.has(r.n)) continue;
      const linked = extra.links.flatMap((l) => (l.source === r.n ? [l.target] : l.target === r.n ? [l.source] : []));
      let anchors = linked.map((id) => placed.get(id)).filter((n): n is GNode => n?.x !== undefined);
      if (!anchors.length && selected && placed.get(selected)?.x !== undefined) anchors = [placed.get(selected)!];
      const node: GNode = { ...r, id: r.n };
      if (anchors.length) {
        const mean = (k: 'x' | 'y' | 'z') => anchors.reduce((s, n) => s + (n[k] ?? 0), 0) / anchors.length;
        // Linked to one placed node: somewhere on a ring around it, so a fan of new nodes does not
        // pile up on one spot. Linked to several: between them.
        const angle = Math.random() * 2 * Math.PI, tilt = Math.random() * Math.PI;
        const reach = anchors.length === 1 ? 60 + Math.random() * 50 : 15;
        Object.assign(node, {
          x: mean('x') + reach * Math.cos(angle) * Math.sin(tilt),
          y: mean('y') + reach * Math.sin(angle) * Math.sin(tilt),
          z: mean('z') + reach * Math.cos(tilt),
        });
      }
      nodes.push(node);
      placed.set(r.n, node);
    }
    const links: GLink[] = [
      ...(current ? current.links.filter((l) => !l.extra) : graph.links.map((l) => ({ ...l }))),
      ...extra.links.map((l) => ({ ...l, extra: true })),
    ];
    return { nodes, links };
  }

  // ---- the two renderers; `view` is whichever is on screen

  let view: {
    focus(id: string): void; reset(): void; refresh(): void; update(): void; destroy(): void; resize(w: number, hgt: number): void;
  } | undefined;

  /** Pins every node where it is, so adding or removing a selection's extras leaves the rest still. */
  const pinAll = (nodes: GNode[], three: boolean) => nodes.forEach((n) => {
    n.fx = n.x; n.fy = n.y;
    if (three) n.fz = n.z;
  });

  function make2D() {
    const REL = 2.2;              // nodeRelSize: radius = REL * sqrt(nodeVal)
    const PAGE = '#f6f7f9';       // page colour, used for the label halo and node rings
    // Vulnerable packages are mostly small, so they get a minimum size to stay visible.
    const radius = (n: PackageRecord) => Math.max(Math.sqrt(nodeSize(n)) * REL,
      ownAdvisory(n) ? 5 : isExposed(n) ? 3.5 : 0);

    const fg = new ForceGraph<GNode, GLink>(stage)
      .graphData(merged())
      .backgroundColor('rgba(0,0,0,0)')
      .nodeRelSize(REL)
      .nodeVal((n) => (radius(n) / REL) ** 2)     // keeps the hover area the size of the drawn circle
      .nodeLabel(tooltipHtml)
      .nodeCanvasObject((n, ctx, scale) => {
        const r = radius(n);
        ctx.globalAlpha = dimmed(n.id) ? 0.15 : 1;
        // A soft orange ring for exposed packages, a stronger one on the selection's exposure path
        // and on the packages it passes exposure on to.
        const onPath = !!selected && (traceNodes.has(n.id) || spread.has(n.id) || spreadOld.has(n.id));
        const ring = ringOf(n);
        if (ring || onPath) {
          ctx.beginPath();
          ctx.arc(n.x!, n.y!, r + 2.5 / scale, 0, 2 * Math.PI);
          ctx.strokeStyle = !onPath ? ring! : spreadOld.has(n.id) ? COLORS.peach : COLORS.orange;
          ctx.lineWidth = (onPath ? 2 : 2.5) / scale;
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.arc(n.x!, n.y!, r, 0, 2 * Math.PI);
        ctx.fillStyle = fillOf(n, lit(n.id));
        ctx.fill();
        ctx.strokeStyle = n.id === selected ? '#191919' : '#fff';
        // the white ring is capped so it never swallows a small node when zoomed out
        ctx.lineWidth = n.id === selected ? 2.5 / scale : Math.min(1.2 / scale, r * 0.3);
        ctx.stroke();
        ctx.globalAlpha = 1;
      })
      // Labels are drawn after all nodes and links so they sit on top. Each frame they are placed
      // in priority order and a label that would overlap one already placed is skipped.
      .onRenderFramePost((ctx, scale) => {
        const limit = labelLimit(scale / fitScale());
        const wanted = fg.graphData().nodes.filter((n) => n.id === hovered
          || (selected ? highlight.has(n.id) : rank(n) <= limit || (ownAdvisory(n) && rank(n) <= limit * 4)));
        const priority = (n: GNode) => n.id === hovered ? -4 : n.id === selected ? -3 : traceNodes.has(n.id) ? -2
          : ownAdvisory(n) ? -1 : rank(n);
        wanted.sort((a, b) => priority(a) - priority(b));
        const placed: [number, number, number, number][] = [];
        ctx.textBaseline = 'middle';
        ctx.lineJoin = 'round';
        for (const n of wanted) {
          const size = (rank(n) <= 10 || n.id === selected ? 13 : 11.5) / scale;
          ctx.font = `${n.id === selected ? 600 : 500} ${size}px Inter, "Helvetica Neue", Arial, sans-serif`;
          const x = n.x! + radius(n) + 4 / scale, y = n.y!;
          const box: [number, number, number, number] = [x, y - size / 2, x + ctx.measureText(n.id).width, y + size / 2];
          const clash = placed.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]);
          if (clash && n.id !== hovered && n.id !== selected) continue;
          placed.push(box);
          ctx.strokeStyle = PAGE;
          ctx.lineWidth = 4 / scale;
          ctx.strokeText(n.id, x, y);
          ctx.fillStyle = ownAdvisory(n) ? '#993c1d' : '#191919';
          ctx.fillText(n.id, x, y);
        }
      })
      .linkCurvature(0.15)
      .linkColor((l) => ({
        trace: COLORS.orange, spread: 'rgba(244,114,48,0.6)', spreadOld: 'rgba(244,114,48,0.3)', active: COLORS.focus,
        plain: selected ? 'rgba(138,155,179,0.08)' : plainLinkColour(l, 0.28),
      })[linkKind(l)])
      .linkWidth((l) => ({ trace: 2.2, spread: 1.2, spreadOld: 1, active: 1.2, plain: 0.5 })[linkKind(l)])
      .linkLineDash((l) => (l.virtual || linkKind(l) === 'spreadOld' ? [4, 3] : null))
      .linkDirectionalArrowLength((l) => (linkKind(l) === 'plain' ? 0 : 4))
      .linkDirectionalArrowColor((l) => (linkKind(l) === 'active' ? COLORS.focus : COLORS.orange))
      .linkDirectionalArrowRelPos(0.9)
      .autoPauseRedraw(false)
      .warmupTicks(200)       // lay out before the first frame, so positions are final when we focus
      .cooldownTicks(60)
      .onNodeHover((n) => { hovered = n?.id ?? null; stage.style.cursor = n ? 'pointer' : ''; })
      .onNodeClick((n) => select(n.id))
      .onBackgroundClick(() => select(null));
    fg.d3Force('charge')?.strength(-45);
    // Links added for a selection are longer, so a fan of new leaves spreads out around the package.
    fg.d3Force('link')?.distance((l: GLink) => (l.extra ? 70 : 30));
    const focus = (id: string) => {
      const n = fg.graphData().nodes.find((m) => m.id === id);
      if (n?.x === undefined) return;
      // Frame the package together with everything the selection highlights.
      fg.zoomToFit(600, 80, (m) => m.id === id || highlight.has(m.id));
    };
    // Node positions exist only once the layout has run, so the first view is set when it settles:
    // the selected package if the page opened on one, otherwise the whole graph.
    let settled = false;
    let refit: ReturnType<typeof setTimeout> | undefined;
    // The zoom at which the whole graph fits the canvas, worked out from the layout's bounding box
    // (cached; cleared on resize). Label density is set relative to it.
    let fitCache: number | undefined;
    function fitScale() {
      if (fitCache === undefined) {
        const { x, y } = fg.getGraphBbox((n) => byName.has(n.id));
        fitCache = Math.min(fg.width() / (x[1] - x[0] + 120), fg.height() / (y[1] - y[0] + 120)) || 1;
      }
      return fitCache;
    }
    const firstView = () => {
      if (settled) return;
      settled = true;
      if (selected) focus(selected); else fg.zoomToFit(600, 60, (n) => byName.has(n.id));
    };
    // The warm-up ticks run before the first frame, so positions are close to final by then; the
    // first view does not wait for the layout to stop (which takes long in a background tab).
    setTimeout(firstView, 100);
    fg.onEngineStop(() => {
      pinAll(fg.graphData().nodes, false);
      firstView();
    });
    return {
      focus,
      reset() { fg.zoomToFit(600, 60, (n) => byName.has(n.id)); },
      refresh() { /* redraws every frame (autoPauseRedraw off) */ },
      update() { fg.graphData(merged(fg.graphData())); },
      destroy() { fg._destructor(); },
      resize(w: number, hgt: number) {
        fg.width(w).height(hgt);
        fitCache = undefined;
        // After the window changes size, show the whole graph again unless a package is in focus.
        clearTimeout(refit);
        refit = setTimeout(() => { if (settled && !selected) fg.zoomToFit(300, 60); }, 200);
      },
    };
  }

  function make3D(ForceGraph3D: ForceGraph3DClass) {
    let firstTick = false;
    // As in 2D: frame the package together with everything the selection highlights.
    const focus = (id: string) => {
      const n = fg.graphData().nodes.find((m) => m.id === id);
      if (n?.x === undefined) return;
      fg.zoomToFit(1000, 30, (m) => m.id === id || highlight.has(m.id));
    };
    // The 3D constructor is not generic in its typings, so the node and link types are given here.
    const fg = (new ForceGraph3D(stage) as unknown as ForceGraph3DInstance<GNode, GLink>)
      .graphData(merged())
      .backgroundColor('#f4f6fa')
      .showNavInfo(false)
      .nodeRelSize(2.2)
      .nodeVal(nodeSize)
      .nodeOpacity(0.95)
      .nodeColor((n) => (dimmed(n.id) ? '#d9dee6' : fillOf(n, lit(n.id))))
      .nodeLabel(tooltipHtml)
      // While a package is selected the other links fade almost to the background.
      .linkColor((l) => ({
        trace: COLORS.orange, spread: '#f6a77f', spreadOld: '#fbd3bd', active: COLORS.focus,
        plain: selected ? '#e8ebf0' : colour === 'cluster' ? solid(plainLinkColour(l, 0.6)) : intoVulnerable(l) ? '#f6a77f' : '#b5bfcc',
      })[linkKind(l)])
      .linkOpacity(0.35)
      .linkWidth((l) => ({ trace: 1.6, spread: 0.8, spreadOld: 0.5, active: 1.2, plain: 0 })[linkKind(l)])
      // A cone on every link, near the dependency end as in 2D, shows which way it points; links of the selected
      // package get bigger, darker cones.
      .linkDirectionalArrowLength((l) => (linkKind(l) !== 'plain' ? 3 : selected ? 0 : 1.2))
      .linkDirectionalArrowRelPos(0.9)
      .linkDirectionalArrowColor((l) => ({
        trace: COLORS.orange, spread: '#f6a77f', spreadOld: '#fbd3bd', active: COLORS.focus,
        plain: colour === 'exposure' && intoVulnerable(l) ? '#f6a77f' : '#9aa5b5',
      })[linkKind(l)])
      .warmupTicks(200)
      .cooldownTicks(60)
      // The first tick comes after the warm-up, when positions exist: set the first view then.
      .onEngineTick(() => {
        if (firstTick) return;
        firstTick = true;
        setTimeout(() => (selected ? focus(selected) : fg.zoomToFit(600, 40, (n) => byName.has(n.id))), 50);
      })
      .onEngineStop(() => pinAll(fg.graphData().nodes, true))
      .onNodeHover((n) => {
        hovered = n?.id ?? null;
        stage.style.cursor = n ? 'pointer' : '';
        if (!selected) repaint();
      })
      .onNodeClick((n) => select(n.id))
      .onBackgroundClick(() => select(null));
    fg.d3Force('charge')?.strength(-45);
    fg.d3Force('link')?.distance((l: GLink) => (l.extra ? 70 : 30));
    /** Re-applies the colour and size accessors, so the 3D objects pick up a new selection or hover. */
    function repaint() {
      fg.nodeColor(fg.nodeColor()).linkColor(fg.linkColor()).linkWidth(fg.linkWidth())
        .linkDirectionalArrowLength(fg.linkDirectionalArrowLength()).linkDirectionalArrowColor(fg.linkDirectionalArrowColor());
    }
    return {
      focus,
      reset() {
        // Dragging the trackball can roll the camera; put "up" back, then frame the whole graph.
        fg.camera().up.set(0, 1, 0);
        const { x, y, z } = fg.cameraPosition();
        fg.cameraPosition({ x: 0, y: 0, z: Math.hypot(x, y, z) }, { x: 0, y: 0, z: 0 }, 600);
        setTimeout(() => fg.zoomToFit(600, 40, (n) => byName.has(n.id)), 650);
      },
      refresh: repaint,
      update() { fg.graphData(merged(fg.graphData())); },
      destroy() { fg._destructor(); },
      resize(w: number, hgt: number) { fg.width(w).height(hgt); },
    };
  }

  let modeRequest = 0;
  async function setMode(mode: '2D' | '3D') {
    const request = ++modeRequest;
    modeButtons.forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
    // import() fetches the 3D bundle the first time; later calls reuse it.
    const ForceGraph3D = mode === '3D' ? (await import('3d-force-graph')).default : undefined;
    if (request !== modeRequest) return;      // the user switched again while it was loading
    view?.destroy();
    stage.replaceChildren();
    view = ForceGraph3D ? make3D(ForceGraph3D) : make2D();
    view.resize(stage.clientWidth, stage.clientHeight);
    // (each renderer sets its own first view once its layout has positions)
  }
  modeButtons.forEach((b) => b.addEventListener('click', () => setMode(b.dataset.mode as '2D' | '3D')));
  resetButton.addEventListener('click', () => view?.reset());
  const exposureLegend = toolbar.querySelector<HTMLElement>('.exposure-legend')!;
  function setColour(value: Colour) {
    colour = value;
    colourButtons.forEach((b) => b.classList.toggle('active', b.dataset.colour === value));
    clusterLegend.hidden = value !== 'cluster';
    exposureLegend.hidden = value === 'cluster';
    toolbar.querySelectorAll<HTMLElement>('.exposure-only').forEach((e) => (e.hidden = value === 'cluster'));
    toolbar.querySelectorAll<HTMLElement>('.cluster-only').forEach((e) => (e.hidden = value !== 'cluster'));
    view?.refresh();
  }
  colourButtons.forEach((b) => b.addEventListener('click', () => setColour(b.dataset.colour as Colour)));
  if (clusters) {
    clusterLegend.append(
      ...clusters.names.map((name, i) => h('span', {}, h('i', { style: `background:${HUES[i]}` }), name)),
      h('span', {}, h('i', { style: `background:${OTHER}` }), 'Other clusters'),
      h('span', {}, h('i', { class: 'ring-orange' }), 'Orange ring (2D): has an advisory'));
  } else {
    colourButtons[1].setAttribute('disabled', '');
    colourButtons[1].title = 'Cluster colours need the ecosystem map data (analysis/cluster_map.py)';
  }
  setColour('exposure');
  new ResizeObserver(() => view?.resize(stage.clientWidth, stage.clientHeight)).observe(stage);

  // ---- the lookup panel

  const input = h('input', { type: 'search', placeholder: 'requests', 'aria-label': 'Package name', autocomplete: 'off' });
  const suggestions = h('ul', { class: 'suggestions', role: 'listbox' });
  const card = h('div', { class: 'card-slot' });
  const examples = h('div', { class: 'examples' }, 'Try ',
    ...['idna', 'requests', 'nltk', 'urllib3'].map((name) => {
      const b = h('button', { type: 'button', class: 'chip' }, name);
      b.addEventListener('click', () => select(name));
      return b;
    }));
  panel.replaceChildren(h('label', { class: 'search-label' }, 'Look up a PyPI package'),
    h('div', { class: 'search' }, input, suggestions), examples, card);

  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    const starts = q ? names.filter((n) => n.startsWith(q)).slice(0, 8) : [];
    const contains = q && starts.length < 8 ? names.filter((n) => !n.startsWith(q) && n.includes(q)).slice(0, 8 - starts.length) : [];
    suggestions.replaceChildren(...[...starts, ...contains].map((name) => {
      const li = h('li', { role: 'option' }, name, byName.has(name) ? h('span', { class: 'in-graph' }, 'in graph') : null);
      li.addEventListener('mousedown', (e) => { e.preventDefault(); select(name); });
      return li;
    }));
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && input.value.trim()) select(suggestions.querySelector('li')?.firstChild?.textContent ?? input.value);
    if (e.key === 'Escape') suggestions.replaceChildren();
  });
  input.addEventListener('blur', () => suggestions.replaceChildren());

  /** Works out what a selected package adds to the graph and which nodes and links it highlights. */
  async function selectionGraph(p: PackageRecord) {
    const links = new Map<string, PlainLink>();
    const add = (source: string, target: string, virtual = false) => {
      if (source !== target && !baseLinks.has(linkKey(source, target))) links.set(linkKey(source, target), { source, target, virtual });
    };
    const trace = new Set<string>(), traceNames = new Set<string>();   // the selected package itself is not on a path
    for (const [, , , , hops, complete] of p.t ?? []) {
      const chain = (hops as (Hop | string)[]).map((hop) => (typeof hop === 'string' ? hop : hop[0]));
      const path = complete ? [p.n, ...chain] : chain;
      chain.forEach((n) => traceNames.add(n));
      for (let i = 1; i < path.length; i++) {
        trace.add(linkKey(path[i - 1], path[i]));
        add(path[i - 1], path[i]);
      }
    }
    for (const d of p.dp ?? []) add(p.n, d);
    for (const u of p.ub ?? []) add(u, p.n);
    const passes = new Set((p.o?.tl ?? []).filter((n) => n !== p.n));
    const passesOld = new Set((p.o?.to ?? []).filter((n) => n !== p.n));
    const users = new Set(p.ub ?? []);
    for (const s of [...passes, ...passesOld]) if (!users.has(s)) add(s, p.n, true);

    const shown = new Set([p.n, ...(p.dp ?? []), ...(p.ub ?? []), ...traceNames, ...passes, ...passesOld]);
    const missing = [...shown].filter((n) => !byName.has(n));
    const found = await Promise.all(missing.map(async (n) => (n === p.n ? p : records.get(n) ?? await lookup(n).catch(() => undefined))));
    // A package with no stable release in the snapshot has no record; it is drawn as a small gray node.
    const nodes = missing.map((n, i): PackageRecord => found[i] ?? { n, v: '', s: 'unresolved', d: 0 });
    return { nodes, links: [...links.values()], shown, trace, traceNames, passes, passesOld };
  }

  let selectRequest = 0;
  async function select(name: string | null) {
    const request = ++selectRequest;
    selected = null;
    highlight = new Set(); traceNodes = new Set(); traceLinks = new Set(); spread = new Set(); spreadOld = new Set();
    extra = { nodes: [], links: [] };
    view?.update();
    view?.refresh();
    onSelect(name);
    suggestions.replaceChildren();
    if (!name) { card.replaceChildren(); return; }
    input.value = name;
    card.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    try {
      const record = await lookup(name);
      if (request !== selectRequest) return;   // another package was chosen meanwhile
      if (!record) {
        card.replaceChildren(h('p', { class: 'muted' }, `No stable release of “${name}” in the snapshot.`));
        return;
      }
      card.replaceChildren(packageCard(record));
      const added = await selectionGraph(record);
      if (request !== selectRequest) return;
      selected = record.n;
      highlight = added.shown; traceNodes = added.traceNames; traceLinks = added.trace;
      spread = added.passes; spreadOld = added.passesOld;
      extra = { nodes: added.nodes, links: added.links };
      view?.update();
      view?.refresh();
      // Give the layout a moment to place the added nodes before framing them.
      setTimeout(() => { if (selected === record.n) view?.focus(record.n); }, added.nodes.length ? 400 : 0);
    } catch (error) {
      if (request === selectRequest) {
        card.replaceChildren(h('p', { class: 'error' }, `Couldn't load the package data. ${(error as Error).message}`));
      }
    }
  }

  const chip = (name: string, cls = 'chip', label = name) => {
    const b = h('button', { type: 'button', class: cls }, label);
    b.addEventListener('click', () => select(name));
    return b;
  };

  function packageCard(p: PackageRecord) {
    const rank = (r: number | null | undefined) => (r ? `#${count.format(r)}` : '—');
    const chips = (list: string[] | undefined, label: string, total: number) => list?.length
      ? h('div', { class: 'neighbours' }, h('span', { class: 'muted' }, label),
        ...list.map((n) => chip(n)),
        total > list.length ? h('span', { class: 'muted' }, `+${count.format(total - list.length)}`) : null)
      : null;
    const status = p.s === 'complete' ? null
      : h('p', { class: 'note' }, p.s === 'unresolved'
        ? 'deps.dev could not resolve this release, so its exposure is not assessed.'
        : 'Some dependencies of this release could not be matched to a version, so its exposure is not assessed.');
    const layers: [Layer, number][] | undefined = p.e && [['self', p.e[0]], ['direct', p.e[1]], ['deep', p.e[2]]];
    return h('div', { class: 'package' },
      h('div', { class: 'package-head' }, h('h3', {}, p.n), h('span', { class: 'version' }, p.v)),
      h('div', { class: 'metrics' },
        metric('Direct dependents', p.dd !== undefined ? count.format(p.dd) : '0', rank(p.r?.[0])),
        metric('At any depth', p.td !== undefined ? count.format(p.td) : '0', rank(p.r?.[1])),
        metric('PageRank', p.pr !== undefined ? p.pr.toExponential(2) : '—', rank(p.r?.[2]))),
      status,
      layers && h('div', { class: 'layers' }, ...layers.map(([layer, hit]) =>
        h('div', { class: hit ? 'layer hit' : 'layer clear' },
          h('span', { class: 'mark', 'aria-hidden': 'true' }, hit ? '!' : '✓'),
          h('span', {}, LAYER_NAMES[layer]),
          h('span', { class: 'muted' }, hit ? 'advisory found' : 'none known')))),
      p.t?.length && Array.isArray(p.t[0][4][0]) ? traceSection(p) : null,
      // (a record written by an older export has `o` and the hops in another shape: skip them)
      p.o && !Array.isArray(p.o) ? passesSection(p) : null,
      p.a?.length ? advisoryTable(p) : null,
      byName.has(p.n) ? null : h('p', { class: 'note' },
        `Added to the graph for this lookup: by default it shows the ${count.format(byName.size)} most central packages by PageRank.`),
      chips(p.dp, 'Depends on', p.dpn ?? p.dp?.length ?? 0),
      chips(p.ub, 'Used by', p.dd ?? 0));
  }

  /**
   * A hop of an exposure chain. Its tier says how analysis/export_web.py chose it as the parent of
   * the next hop; tiers 3 and 4 are guesses and get a "?" and a tooltip saying why.
   */
  function hopChip([n, v, latest, tier]: Hop, next: Hop | undefined, vulnerable: boolean) {
    const b = chip(n, `chip${vulnerable ? ' vulnerable' : ''}${latest ? '' : ' old'}${tier && tier >= 3 ? ' guess' : ''}`,
      `${n} ${v}`);
    if (next && tier === 3) {
      b.title = `Version can't be verified: ${n} ${v} is not among the downloaded releases, so whether it `
        + `resolves ${next[0]} ${next[1]} is unknown (its latest release depends on ${next[0]}).`;
    } else if (next && tier === 4) {
      b.title = `Inferred by PageRank, versions differ: ${n} ${v} resolves another version of ${next[0]}, `
        + `and no package in the graph that resolves ${next[0]} ${next[1]} depends on it.`;
    }
    if (b.title) b.append(h('span', { class: 'guess-mark', 'aria-hidden': 'true' }, '?'));
    return b;
  }

  /** Each vulnerable dependency with the chain of packages it is reached through. */
  function traceSection(p: PackageRecord) {
    return h('div', { class: 'trace' },
      h('div', { class: 'section-title' }, 'Where the exposure comes from'),
      h('p', { class: 'muted small' }, 'These paths are inferred: deps.dev records which packages are in a '
        + 'release\'s graph, not which package pulled each one in. A ? marks a step whose version could not be '
        + 'checked or does not match; hover it for why.'),
      // Each hop shows the version this release resolves; an older one than the latest is marked.
      ...p.t!.map(([, , advisories, cvss, hops, complete]) => h('div', { class: 'trace-row' },
        h('div', { class: 'chain' },
          h('span', { class: 'chip self' }, p.n),
          ...(complete ? [] : [h('span', { class: 'arrow' }, '→'), h('span', { class: 'muted' }, '…')]),
          ...hops.flatMap((hop, i) => [h('span', { class: 'arrow' }, '→'),
            hopChip(hop, hops[i + 1], i === hops.length - 1)])),
        h('div', { class: 'muted' }, plural(advisories, 'advisory', 'advisories'),
          cvss === null ? '' : `, highest CVSS ${cvss.toFixed(1)}`))),
      p.tm ? h('p', { class: 'muted' }, `and ${plural(p.tm, 'more vulnerable package', 'more vulnerable packages')}`) : null);
  }

  /**
   * The releases whose traced exposure path runs through this package, split by the version of it
   * they resolve: its latest release, or an older version they still pin.
   */
  function passesSection(p: PackageRecord) {
    const { l: [latest, latestDirect], ol: [older, olderDirect], tl, to, ov } = p.o!;
    const chips = (names: string[], total: number, cls: string) => h('div', { class: 'neighbours' },
      ...names.map((n) => chip(n, cls)),
      total > names.length ? h('span', { class: 'muted' }, `+${count.format(total - names.length)}`) : null);
    return h('div', { class: 'trace' },
      h('div', { class: 'section-title' }, 'Where it passes on'),
      h('p', { class: 'muted small' }, 'Counted along the inferred exposure paths, so these numbers rest on '
        + 'the same inference: a release counts here when its path runs through this package.'),
      latest
        ? h('div', {},
          h('p', {}, `Through its latest release (${p.v}): ${plural(latest, 'release', 'releases')}`
            + ` (${count.format(latestDirect)} depend on it directly).`),
          chips(tl, latest, 'chip vulnerable'))
        : h('p', {}, `Its latest release (${p.v}) passes on no traced exposure.`),
      older ? h('div', { class: 'older' },
        h('p', {}, `Through older versions they still resolve: ${plural(older, 'release', 'releases')}`
          + ` (${count.format(olderDirect)} directly), most often `
          + ov.map(([v, n]) => `${v} (${count.format(n)})`).join(', ') + '.'),
        chips(to, older, 'chip vulnerable old')) : null);
  }

  const metric = (label: string, value: string, rankText: string) =>
    h('div', { class: 'metric' }, h('div', { class: 'metric-label' }, label), h('div', { class: 'metric-value' }, value),
      h('div', { class: 'metric-rank' }, rankText));

  function advisoryTable(p: PackageRecord) {
    return h('div', { class: 'advisories' },
      h('div', { class: 'advisories-title' }, plural(p.na ?? p.a!.length, 'known advisory', 'known advisories')),
      h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Advisory'), h('th', {}, 'Where'), h('th', {}, 'CVSS'))),
        h('tbody', {}, ...p.a!.map(([id, layer, via, viaVersion, cvss, malicious]) => h('tr', {},
          h('td', {}, id, malicious ? h('span', { class: 'tag' }, 'malicious package') : null),
          layer === 'self'
            ? h('td', {}, LAYER_NAMES.self)
            : h('td', {}, `${via} ${viaVersion}`, h('div', { class: 'muted' }, LAYER_NAMES[layer])),
          h('td', { class: 'num' }, cvss === null ? '—' : cvss.toFixed(1)))))),
      p.more ? h('p', { class: 'muted' }, `and ${p.more} more rows`) : null);
  }

  // Select first so the new renderer knows which package to fly to once its layout has run.
  if (initial) select(initial);
  setMode('2D');
  return { select };
}
