// The Findings view: a mind map of the five findings (left) and the open finding's chart (right).
//
// The map is one SVG with fixed coordinates. Opening a branch adds the class "open" to it; the CSS
// in style.css then fades its two leaves in and colours the branch. Left/right arrow keys step
// through the findings in order, which is the order of the talk.
import { findings, type Finding } from './charts';
import { h, s } from './dom';

const CX = 380, CY = 270;                 // map centre in viewBox units (760 x 540)
const BRANCHES: [number, number][] = [    // branch box centres, clockwise from top left
  [175, 90], [585, 90], [640, 300], [380, 480], [130, 300],
];

/** A smooth curve from (x1, y1) to (x2, y2) that leaves and enters horizontally. */
function curve(x1: number, y1: number, x2: number, y2: number) {
  const mx = (x1 + x2) / 2;
  return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
}

/** Rough width of a leaf label at 13px, so its pill can be sized before it is measured. */
const pillWidth = (text: string) => text.length * 7.4 + 26;

function branch(f: Finding, index: number, onOpen: (i: number) => void) {
  const [bx, by] = BRANCHES[index];
  // Leaves hang below the branch box; the bottom branch has no room below, so they go left and right.
  const below = by < CY + 120;
  const pills = f.leaves.map((leaf, i) => {
    const w = pillWidth(leaf);
    const x = below ? bx - w / 2 : i === 0 ? bx - 95 - w : bx + 95;
    const y = below ? by + 46 + i * 34 : by - 13;
    return { leaf, w, x, y };
  });
  const g = s('g', { class: 'branch', tabindex: 0, role: 'button', 'aria-label': `${f.title}: ${f.key}` },
    s('path', { d: curve(CX, CY, bx, by), class: 'trunk', style: `--delay:${index * 90}ms` }),
    ...pills.map(({ leaf, w, x, y }, i) => s('g', { class: 'leaf', style: `--delay:${i * 90}ms` },
      below
        ? s('line', { x1: bx, y1: i === 0 ? by + 32 : y - 8, x2: bx, y2: y, class: 'twig' })   // node to pill 1, pill 1 to pill 2
        : s('line', { x1: i === 0 ? bx - 85 : bx + 85, y1: by, x2: i === 0 ? x + w : x, y2: by, class: 'twig' }),
      s('rect', { x, y, width: w, height: 26, rx: 13 }),
      s('text', { x: x + w / 2, y: y + 17.5, 'text-anchor': 'middle' }, leaf))),
    s('g', { class: 'node', style: `--delay:${150 + index * 90}ms` },
      s('rect', { x: bx - 85, y: by - 32, width: 170, height: 64, rx: 16 }),
      s('text', { x: bx, y: by - 5, 'text-anchor': 'middle', class: 'node-title' }, f.title),
      s('text', { x: bx, y: by + 16, 'text-anchor': 'middle', class: 'node-key' }, f.key)));
  g.addEventListener('click', () => onOpen(index));
  g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') onOpen(index); });
  return g;
}

export function mountFindings(root: HTMLElement, initial: number | undefined, onChange: (i: number) => void) {
  const panel = h('article', { class: 'panel finding' });
  const branches: SVGGElement[] = [];
  let current = -1;

  const button = (label: string, action: () => void) => {
    const b = h('button', { type: 'button' }, label);
    b.addEventListener('click', action);
    return b;
  };

  const intro = h('article', { class: 'panel finding intro' },
    h('div', { class: 'eyebrow' }, 'deps.dev snapshot · 877,701 PyPI packages · 9.95M versions'),
    h('h2', {}, 'Known vulnerabilities reach PyPI packages through their dependencies'),
    h('p', { class: 'subtitle' },
      'We traced every latest stable release through its full resolved dependency graph and joined it with known ' +
      'advisories. Pick a branch, or press the right arrow key, to walk through the five findings.'),
    button('Start with finding 1', () => open(0)));

  function open(i: number) {
    if (i === current) return;
    current = i;
    if (intro.isConnected) intro.replaceWith(panel);
    branches.forEach((b, j) => b.classList.toggle('open', j === i));
    const f = findings[i];
    panel.replaceChildren(
      h('div', { class: 'eyebrow' }, `Finding ${i + 1} of ${findings.length} · ${f.title}`),
      h('h2', {}, f.headline),
      h('p', { class: 'subtitle' }, f.subtitle),
      f.render(),
      h('p', { class: 'takeaway' }, f.takeaway),
      h('div', { class: 'stepper' },
        button('Previous', () => open((i + findings.length - 1) % findings.length)),
        button('Next finding', () => open((i + 1) % findings.length))));
    panel.classList.remove('enter');
    void panel.offsetWidth;          // reading layout here restarts the CSS enter animation
    panel.classList.add('enter');
    onChange(i);
  }

  findings.forEach((f, i) => branches.push(branch(f, i, open)));
  const map = s('svg', { viewBox: '0 0 760 540', class: 'mindmap', role: 'group', 'aria-label': 'Findings mind map' },
    ...branches,
    s('g', { class: 'hub' },
      s('circle', { cx: CX, cy: CY, r: 82 }),
      s('text', { x: CX, y: CY - 6, 'text-anchor': 'middle', class: 'hub-title' }, 'PyPI dependency'),
      s('text', { x: CX, y: CY + 16, 'text-anchor': 'middle', class: 'hub-title' }, 'exposure')));
  root.replaceChildren(h('div', { class: 'findings-layout' }, h('div', { class: 'map-wrap' }, map), intro));

  document.addEventListener('keydown', (e) => {
    if (root.hidden || (e.target as HTMLElement).closest('input')) return;
    const n = findings.length;
    if (e.key === 'ArrowRight') open(current < 0 ? 0 : (current + 1) % n);
    if (e.key === 'ArrowLeft') open(current < 0 ? 0 : (current + n - 1) % n);
  });
  requestAnimationFrame(() => map.classList.add('grown'));   // triggers the grow-in transition
  if (initial !== undefined) open(initial);
  return { open };
}
