// Small helpers for building HTML and SVG without a framework, plus number formats and scales.
//
// h('div', {class: 'card'}, 'text', child) creates <div class="card">text<child/></div>.
// Strings become text nodes (never parsed as HTML), so package names from the data are safe.

type Attrs = Record<string, string | number | boolean | undefined>;
type Child = Node | string | number | null | undefined | false;

function apply<E extends Element>(el: E, attrs: Attrs, children: Child[]): E {
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === false) continue;
    el.setAttribute(key, value === true ? '' : String(value));
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}

export function h<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Attrs = {}, ...children: Child[]) {
  return apply(document.createElement(tag), attrs, children);
}

const SVG_NS = 'http://www.w3.org/2000/svg';

export function s<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Attrs = {}, ...children: Child[]) {
  return apply(document.createElementNS(SVG_NS, tag) as SVGElementTagNameMap[K], attrs, children);
}

export const count = new Intl.NumberFormat('en-US');
export const pct = (share: number, digits = 1) => `${(share * 100).toFixed(digits)}%`;

/** A linear scale: maps the domain interval onto the range interval. */
export function linear([d0, d1]: [number, number], [r0, r1]: [number, number]) {
  return (v: number) => r0 + ((v - d0) / (d1 - d0)) * (r1 - r0);
}

/** A logarithmic scale (base does not matter for the mapping). */
export function logScale([d0, d1]: [number, number], [r0, r1]: [number, number]) {
  const l0 = Math.log(d0), l1 = Math.log(d1);
  return (v: number) => r0 + ((Math.log(v) - l0) / (l1 - l0)) * (r1 - r0);
}

// ---- tooltip: one shared element that follows the pointer over any mark given a text

const tip = () => document.getElementById('tooltip')!;

/** Show `lines` next to the pointer while it is over `el`. The first line is set in bold. */
export function tooltip(el: Element, lines: () => string[]) {
  el.addEventListener('pointermove', (event) => {
    const e = event as PointerEvent;
    const box = tip();
    box.replaceChildren(...lines().map((line, i) => h(i === 0 ? 'strong' : 'div', {}, line)));
    box.hidden = false;
    const x = Math.min(e.clientX + 14, window.innerWidth - box.offsetWidth - 8);
    box.style.left = `${x}px`;
    box.style.top = `${e.clientY + 14}px`;
  });
  el.addEventListener('pointerleave', () => { tip().hidden = true; });
}
