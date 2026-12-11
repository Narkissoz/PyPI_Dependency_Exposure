// The Ecosystem map view: every PyPI package with a direct dependency link, one point each, at the
// position analysis/cluster_map.py computed (packages used together sit together).
//
// About 517k points is too many for SVG or canvas circles, so this draws them with plain WebGL:
// the positions and colours sit in GPU buffers and one gl.drawArrays(gl.POINTS) call paints all of
// them. Panning and zooming only change two uniforms (the view centre and scale), so it stays
// smooth. Hovering finds the nearest point through a grid index built once on load.
import { count, h } from './dom';
import { HUES, OTHER, mapUrl, type MapMeta } from './clusters';

type Mode = 'clusters' | 'exposure';

const url = mapUrl;
const BACKGROUND = [0.965, 0.969, 0.976];   // --page
const LABELLED = 16;                       // clusters named on the map
const FLAG_EXPOSED = 1, FLAG_INCOMPLETE = 2, FLAG_HUB = 4;

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

async function load() {
  const [buffer, meta, names] = await Promise.all([
    fetch(url('points.bin')).then((r) => { if (!r.ok) throw new Error(`points.bin: ${r.status}`); return r.arrayBuffer(); }),
    fetch(url('meta.json')).then((r) => r.json() as Promise<MapMeta>),
    fetch(url('names.txt')).then((r) => r.text()).then((t) => t.split('\n')),
  ]);
  const n = names.length;
  // points.bin is x[n] float32, y[n] float32, cluster[n] uint8, flags[n] uint8, little-endian.
  return {
    meta, names, n,
    x: new Float32Array(buffer, 0, n),
    y: new Float32Array(buffer, 4 * n, n),
    cluster: new Uint8Array(buffer, 8 * n, n),
    flags: new Uint8Array(buffer, 9 * n, n),
  };
}
type MapData = Awaited<ReturnType<typeof load>>;

/** Buckets the points into a GRID x GRID index over the map, for nearest-point lookups. */
function gridIndex(d: MapData) {
  const GRID = 256, LO = -1.25, CELL = 2.5 / GRID;
  const cellOf = (v: number) => Math.min(GRID - 1, Math.max(0, Math.floor((v - LO) / CELL)));
  const cells = new Uint32Array(d.n);
  const counts = new Uint32Array(GRID * GRID + 1);
  for (let i = 0; i < d.n; i++) { cells[i] = cellOf(d.y[i]) * GRID + cellOf(d.x[i]); counts[cells[i] + 1]++; }
  for (let c = 0; c < GRID * GRID; c++) counts[c + 1] += counts[c];   // counts[c] = first slot of cell c
  const order = new Uint32Array(d.n);
  const fill = counts.slice();
  for (let i = 0; i < d.n; i++) order[fill[cells[i]]++] = i;
  return function nearest(px: number, py: number, radius: number) {
    let best = -1, bestD = radius * radius;
    for (let cy = cellOf(py - radius); cy <= cellOf(py + radius); cy++) {
      for (let cx = cellOf(px - radius); cx <= cellOf(px + radius); cx++) {
        const c = cy * GRID + cx;
        for (let k = counts[c]; k < counts[c + 1]; k++) {
          const i = order[k], dx = d.x[i] - px, dy = d.y[i] - py, dd = dx * dx + dy * dy;
          // a hub wins over a leaf at a similar distance, so the big names are easy to hover
          const score = d.flags[i] & FLAG_HUB ? dd * 0.4 : dd;
          if (score < bestD) { bestD = score; best = i; }
        }
      }
    }
    return best;
  };
}

const VERTEX = `
attribute vec2 a_pos;
attribute vec4 a_color;
attribute float a_size;
uniform vec2 u_center;
uniform vec2 u_scale;
uniform float u_point;
varying vec4 v_color;
void main() {
  gl_Position = vec4((a_pos - u_center) * u_scale, 0.0, 1.0);
  gl_PointSize = u_point * a_size;
  v_color = a_color;
}`;
const FRAGMENT = `
precision mediump float;
varying vec4 v_color;
void main() {
  vec2 c = gl_PointCoord * 2.0 - 1.0;
  float r = dot(c, c);
  if (r > 1.0) discard;
  gl_FragColor = vec4(v_color.rgb, v_color.a * (1.0 - smoothstep(0.55, 1.0, r)));
}`;

function program(gl: WebGLRenderingContext) {
  const shader = (type: number, source: string) => {
    const s = gl.createShader(type)!;
    gl.shaderSource(s, source);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) ?? 'shader');
    return s;
  };
  const p = gl.createProgram()!;
  gl.attachShader(p, shader(gl.VERTEX_SHADER, VERTEX));
  gl.attachShader(p, shader(gl.FRAGMENT_SHADER, FRAGMENT));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) ?? 'program');
  return p;
}

export async function mountMap(root: HTMLElement) {
  const canvas = h('canvas', { class: 'map-canvas' });
  const labels = h('div', { class: 'map-labels' });
  const ring = h('div', { class: 'map-ring', hidden: true });
  const tip = h('div', { class: 'map-tip', hidden: true });
  const stage = h('div', { class: 'map-stage' }, canvas, labels, ring, tip);
  const legend = h('div', { class: 'map-legend' });
  const modeButtons = (['clusters', 'exposure'] as const).map((m) =>
    h('button', { type: 'button', 'data-mode': m }, m === 'clusters' ? 'Clusters' : 'Exposure'));
  const search = h('input', { type: 'search', placeholder: 'Find a package, e.g. django', 'aria-label': 'Find a package' });
  const summary = h('div', { class: 'graph-note' }, 'Loading the map…');
  const resetButton = h('button', { type: 'button', class: 'reset-view', title: 'Back to the whole map' }, 'Reset view');
  const panel = h('div', { class: 'graph-toolbar map-panel' },
    h('div', { class: 'toolbar-row' },
      h('div', { class: 'segmented', role: 'group', 'aria-label': 'Colour by' }, ...modeButtons),
      resetButton),
    search, legend, summary);
  root.replaceChildren(h('div', { class: 'map-layout' }, stage, panel));

  const d = await load();
  const nearest = gridIndex(d);
  const indexOf = new Map(d.names.map((name, i) => [name, i]));
  summary.replaceChildren(
    `${count.format(d.meta.packages)} packages with a dependency link, ${count.format(d.meta.links)} links. `,
    'Packages that are often used together sit together. Drag to pan, scroll to zoom, click a package to look it up.');

  // ---- GPU buffers

  const gl = canvas.getContext('webgl', { antialias: true, alpha: false })!;
  if (!gl) throw new Error('WebGL is not available in this browser');
  const prog = program(gl);
  gl.useProgram(prog);
  const attribute = (name: string, data: BufferSource, size: number, type: number, normalized: boolean) => {
    const buf = gl.createBuffer()!;
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, name);
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, type, normalized, 0, 0);
    return buf;
  };
  const xy = new Float32Array(2 * d.n);
  for (let i = 0; i < d.n; i++) { xy[2 * i] = d.x[i]; xy[2 * i + 1] = d.y[i]; }
  attribute('a_pos', xy, 2, gl.FLOAT, false);
  const sizes = new Float32Array(d.n);
  for (let i = 0; i < d.n; i++) sizes[i] = d.flags[i] & FLAG_HUB ? 2.4 : 1;
  attribute('a_size', sizes, 1, gl.FLOAT, false);
  const colors = new Uint8Array(4 * d.n);
  const colorBuffer = attribute('a_color', colors, 4, gl.UNSIGNED_BYTE, true);
  const u = (name: string) => gl.getUniformLocation(prog, name);
  const [uCenter, uScale, uPoint] = [u('u_center'), u('u_scale'), u('u_point')];
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

  let mode: Mode = 'clusters';
  function paint(next: Mode) {
    mode = next;
    const hue = HUES.map(rgb), other = rgb(OTHER), exposed = rgb('#f47230'), quiet = rgb('#c3ccd8');
    for (let i = 0; i < d.n; i++) {
      const hub = d.flags[i] & FLAG_HUB;
      let c: number[], a: number;
      if (mode === 'clusters') {
        c = d.cluster[i] < hue.length ? hue[d.cluster[i]] : other;
        a = hub ? 230 : 120;
      } else if (d.flags[i] & FLAG_EXPOSED) {
        c = exposed; a = 230;
      } else {
        c = quiet; a = d.flags[i] & FLAG_INCOMPLETE ? 40 : 90;
      }
      colors.set(c, 4 * i);
      colors[4 * i + 3] = a;
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, colorBuffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, colors);
    modeButtons.forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
    legend.replaceChildren(...legendItems());
    draw();
  }

  function legendItems() {
    if (mode === 'exposure') {
      return [
        h('span', {}, h('i', { class: 'fill-orange' }), `Exposed to a known advisory (${count.format(d.meta.exposed)})`),
        h('span', {}, h('i', { style: 'background:#c3ccd8' }), 'No known advisory'),
      ];
    }
    return [
      ...d.meta.clusters.slice(0, HUES.length).map((c) =>
        h('span', {}, h('i', { style: `background:${HUES[c.id]}` }), `${c.top.slice(0, 2).join(', ')} (${count.format(c.size)})`)),
      h('span', {}, h('i', { style: `background:${OTHER}` }), 'Other clusters'),
    ];
  }

  // ---- view: centre (cx, cy) in map units, zoom 1 shows the whole map

  let cx = 0, cy = 0, zoom = 1, width = 1, height = 1;
  const dpr = () => window.devicePixelRatio || 1;
  const unitPx = () => zoom * Math.min(width, height) / 2.3;        // CSS pixels per map unit
  const toScreen = (x: number, y: number) => [width / 2 + (x - cx) * unitPx(), height / 2 - (y - cy) * unitPx()];
  const toMap = (sx: number, sy: number) => [cx + (sx - width / 2) / unitPx(), cy - (sy - height / 2) / unitPx()];

  const labelEls = d.meta.clusters.slice(0, LABELLED).map((c) =>
    h('div', { class: 'map-label' }, h('strong', {}, c.top[0]), h('span', {}, `${c.top.slice(1, 3).join(', ')}`)));
  labels.replaceChildren(...labelEls);

  let frame = 0;
  function draw() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(BACKGROUND[0], BACKGROUND[1], BACKGROUND[2], 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(uCenter, cx, cy);
      gl.uniform2f(uScale, (2 * unitPx()) / width, (2 * unitPx()) / height);
      gl.uniform1f(uPoint, dpr() * Math.min(9, 1.6 * Math.sqrt(zoom)));
      gl.drawArrays(gl.POINTS, 0, d.n);
      d.meta.clusters.slice(0, LABELLED).forEach((c, i) => {
        const [sx, sy] = toScreen(c.x, c.y);
        labelEls[i].style.transform = `translate(${sx}px, ${sy}px) translate(-50%, -50%)`;
      });
      labels.classList.toggle('faded', zoom > 6);
      if (pinned >= 0) showPoint(pinned);
    });
  }

  function resize() {
    width = stage.clientWidth; height = stage.clientHeight;
    canvas.width = Math.round(width * dpr()); canvas.height = Math.round(height * dpr());
    canvas.style.width = `${width}px`; canvas.style.height = `${height}px`;
    draw();
  }
  new ResizeObserver(resize).observe(stage);

  // ---- interaction

  let pinned = -1;
  function showPoint(i: number) {
    if (i < 0) { ring.hidden = tip.hidden = true; return; }
    const [sx, sy] = toScreen(d.x[i], d.y[i]);
    ring.hidden = tip.hidden = false;
    ring.style.transform = `translate(${sx}px, ${sy}px)`;
    tip.style.transform = `translate(${sx + 12}px, ${sy + 12}px)`;
    const c = d.meta.clusters[d.cluster[i]];
    const status = d.flags[i] & FLAG_EXPOSED ? 'exposed to a known advisory'
      : d.flags[i] & FLAG_INCOMPLETE ? 'graph incomplete' : 'no known advisory';
    tip.innerHTML = '';
    tip.append(h('strong', {}, d.names[i]), c ? `Cluster: ${c.top.slice(0, 2).join(', ')}` : 'Small cluster', h('br', {}), status);
  }

  let drag: { x: number; y: number; cx: number; cy: number; moved: boolean } | null = null;
  canvas.addEventListener('pointerdown', (e) => {
    drag = { x: e.clientX, y: e.clientY, cx, cy, moved: false };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      cx = drag.cx - dx / unitPx(); cy = drag.cy + dy / unitPx();
      draw();
      return;
    }
    if (pinned >= 0) return;
    const rect = canvas.getBoundingClientRect();
    const [mx, my] = toMap(e.clientX - rect.left, e.clientY - rect.top);
    const i = nearest(mx, my, 10 / unitPx());
    canvas.style.cursor = i >= 0 ? 'pointer' : 'grab';
    showPoint(i);
  });
  canvas.addEventListener('pointerup', (e) => {
    const wasClick = drag && !drag.moved;
    drag = null;
    if (!wasClick) return;
    const rect = canvas.getBoundingClientRect();
    const [mx, my] = toMap(e.clientX - rect.left, e.clientY - rect.top);
    const i = nearest(mx, my, 10 / unitPx());
    if (i >= 0) location.hash = `#explore/${d.names[i]}`;
    else { pinned = -1; showPoint(-1); }
  });
  canvas.addEventListener('pointerleave', () => { if (pinned < 0) showPoint(-1); });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
    const [mx, my] = toMap(sx, sy);
    zoom = Math.min(400, Math.max(0.5, zoom * Math.exp(-e.deltaY * 0.0015)));
    // keep the map point under the cursor where it is
    cx = mx - (sx - width / 2) / unitPx();
    cy = my + (sy - height / 2) / unitPx();
    draw();
  }, { passive: false });

  /** Glide the view to a point at a zoom level. */
  function flyTo(x: number, y: number, z: number) {
    const from = { cx, cy, zoom }, start = performance.now();
    const step = (t: number) => {
      const k = Math.min(1, (t - start) / 700), e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
      cx = from.cx + (x - from.cx) * e; cy = from.cy + (y - from.cy) * e;
      zoom = from.zoom * (z / from.zoom) ** e;
      draw();
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  search.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    const name = search.value.trim().toLowerCase().replace(/[-_.]+/g, '-');
    const i = indexOf.get(name) ?? indexOf.get(search.value.trim().toLowerCase()) ?? -1;
    search.classList.toggle('not-found', i < 0);
    pinned = i;
    if (i >= 0) flyTo(d.x[i], d.y[i], 14);
    else showPoint(-1);
  });
  labelEls.forEach((el, k) => el.addEventListener('click', () => {
    const c = d.meta.clusters[k];
    flyTo(c.x, c.y, 4);
  }));
  modeButtons.forEach((b) => b.addEventListener('click', () => paint(b.dataset.mode as Mode)));
  resetButton.addEventListener('click', () => flyTo(0, 0, 1));

  resize();
  paint('clusters');
}
