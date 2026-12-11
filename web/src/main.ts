// Entry point: switches between the three views from the URL hash, so a view can be linked
// directly (#findings/2 opens the second finding, #explore/requests looks up requests, #map).
import './style.css';
import { mountFindings } from './findings';
import { mountExplore } from './explore';
import { mountMap } from './map';

type Route = { view: 'findings' | 'explore' | 'map'; arg?: string };

function parseHash(): Route {
  const [view, arg] = decodeURIComponent(location.hash.slice(1)).split('/');
  return { view: view === 'explore' || view === 'map' ? view : 'findings', arg: arg || undefined };
}

const sections = {
  findings: document.getElementById('findings')!,
  explore: document.getElementById('explore')!,
  map: document.getElementById('map')!,
};
// Each view is built the first time it is shown; later route changes are passed to it.
let findingsView: { open(i: number): void } | undefined;
let exploreView: Promise<{ select(name: string | null): void }> | undefined;
let mapMounted = false;

const showError = (section: HTMLElement, what: string, script: string) => (error: Error) =>
  section.replaceChildren(Object.assign(document.createElement('p'), {
    className: 'error',
    textContent: `Couldn't load the ${what}. Run ${script} first. (${error.message})`,
  }));

/** Replace the hash without adding a history entry for every click inside a view. */
const setHash = (hash: string) => history.replaceState(null, '', hash);

function show(route: Route) {
  for (const [name, el] of Object.entries(sections)) el.hidden = name !== route.view;
  document.querySelectorAll<HTMLAnchorElement>('.tabs a').forEach((a) =>
    a.classList.toggle('active', a.dataset.view === route.view));
  if (route.view === 'findings') {
    const index = route.arg ? Number(route.arg) - 1 : undefined;
    if (!findingsView) findingsView = mountFindings(sections.findings, index, (i) => setHash(`#findings/${i + 1}`));
    else if (index !== undefined) findingsView.open(index);
  }
  if (route.view === 'explore' && exploreView) {
    if (route.arg) exploreView.then((v) => v.select(route.arg!));
  } else if (route.view === 'explore') {
    exploreView = mountExplore(sections.explore, route.arg, (name) => setHash(name ? `#explore/${name}` : '#explore'));
    exploreView.catch(showError(sections.explore, 'graph data', 'analysis/export_web.py'));
  }
  if (route.view === 'map' && !mapMounted) {
    mapMounted = true;
    mountMap(sections.map).catch(showError(sections.map, 'map data', 'analysis/cluster_map.py'));
  }
}

window.addEventListener('hashchange', () => show(parseHash()));
show(parseHash());
