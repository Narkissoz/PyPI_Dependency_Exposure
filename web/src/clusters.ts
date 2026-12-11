// Ecosystem clusters from analysis/cluster_map.py, shared by the map and the Explore graph's
// cluster colours so a cluster has the same colour in both.

export interface Cluster { id: number; size: number; exposed: number; top: string[]; x: number; y: number }
export interface MapMeta { packages: number; links: number; skeleton: number; exposed: number; clusters: Cluster[] }

export const mapUrl = (file: string) => `${import.meta.env.BASE_URL}data/map/${file}`;

// The biggest clusters get a hue, in the dataviz palette's order but without orange and red,
// which the site keeps for "exposed". Every other cluster is neutral; the map labels clusters by
// name and the graph lists them in its legend, so colour is never the only way to tell them apart.
export const HUES = ['#257de0', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2'];
export const OTHER = '#aab6c5';
export const clusterColor = (id: number | undefined) => (id !== undefined && id < HUES.length ? HUES[id] : OTHER);

export const loadMeta = () => fetch(mapUrl('meta.json')).then((r) => {
  if (!r.ok) throw new Error(`meta.json: ${r.status}`);
  return r.json() as Promise<MapMeta>;
});

/** The cluster of each package in the Explore graph, and the names of the coloured clusters. */
export async function loadGraphClusters() {
  const [of, meta] = await Promise.all([
    fetch(mapUrl('graph_clusters.json')).then((r) => {
      if (!r.ok) throw new Error(`graph_clusters.json: ${r.status}`);
      return r.json() as Promise<Record<string, number>>;
    }),
    loadMeta(),
  ]);
  return { of: new Map(Object.entries(of)), names: meta.clusters.slice(0, HUES.length).map((c) => c.top.slice(0, 2).join(', ')) };
}
