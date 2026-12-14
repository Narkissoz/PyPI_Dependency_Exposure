"""Lay out the whole PyPI dependency graph for the site's ecosystem map.

Every package with at least one direct dependency link (about 517k) gets a 2D position and a cluster:

1. The skeleton is the packages with at least --min-dependents direct dependents (about 9k). Two
   skeleton packages are similar when many packages depend on both; the count is normalised by
   how widely each is used (association strength), so requests and numpy, used by everything, do
   not tie the whole graph together. Direct links between skeleton packages are added too.
2. Louvain communities on that similarity graph are the clusters.
3. Every other package joins a cluster by a vote of the packages it is linked to; a specific
   dependency (few dependents) weighs more than a generic one. Packages linked only to newly
   assigned ones follow in later passes.
4. Each cluster is a disc with area in proportion to its size. The discs are packed from the
   biggest down, each next to the clusters it is most similar to, without overlap.
5. Inside its disc, a cluster's skeleton is laid out with a ForceAtlas2-style layout (LinLog
   mode), and every other package goes to the weighted centre of its linked packages in the same
   cluster, with a little jitter, kept inside the disc.

Reads the package records and edges staged in data/web_export by export_web.py (no Spark needed)
and writes web/public/data/map/: points.bin, names.txt and meta.json, plus graph_clusters.json:
the cluster of each package in the Explore graph (web/public/data/graph.json), for its cluster colours.

    python analysis/cluster_map.py [--preview out.png]
"""
import argparse
import json
import time
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT/'data/web_export'
OUT = ROOT/'web/public/data/map'
MAX_DEPS_FOR_PAIRS = 50   # a package with more skeleton dependencies adds no co-usage pairs (meta-packages)
MIN_PAIR_COUNT = 3        # co-usage below this is noise
NEIGHBOURS = 12           # strongest similarities kept per skeleton package
CLUSTERS_NAMED = 24       # clusters listed in meta.json; the rest are folded into "other"


def log(msg, start=time.perf_counter()):
    print(f'[{time.perf_counter() - start:6.1f}s] {msg}', flush=True)


def load():
    """Package names in sorted order, the links as index arrays sorted by (src, dst), and the
    package rows aligned with the names. Spark writes the staged tables in no fixed order, and
    Louvain and the placement depend on the order of the nodes, so sorting here makes the map the
    same on every run of export_web.py."""
    edges = pq.read_table(STAGING/'all_edges').to_pandas()
    packages = pq.read_table(STAGING/'packages', columns=[
        'name', 'status', 'self_hit', 'direct_hit', 'deep_hit', 'transitive_dependents']).to_pandas()
    names = pd.Index(np.unique(np.concatenate([edges['src'].to_numpy(), edges['dst'].to_numpy()])))
    src = names.get_indexer(edges['src']).astype(np.int32)
    dst = names.get_indexer(edges['dst']).astype(np.int32)
    order = np.lexsort((dst, src))
    return names, src[order], dst[order], packages.set_index('name').reindex(names)


def co_usage_pairs(src, dst, in_skeleton, skeleton_id):
    """Counts of (a, b) skeleton pairs that some package depends on together, a < b."""
    keep = in_skeleton[dst]
    s, d = src[keep], skeleton_id[dst[keep]]
    order = np.argsort(s, kind='stable')
    s, d = s[order], d[order]
    starts = np.flatnonzero(np.r_[True, s[1:] != s[:-1]])
    sizes = np.diff(np.r_[starts, len(s)])
    keys = []
    for k in range(2, MAX_DEPS_FOR_PAIRS + 1):
        groups = starts[sizes == k]
        if not len(groups):
            continue
        block = d[groups[:, None] + np.arange(k)]            # one row per package, its k dependencies
        i, j = np.triu_indices(k, 1)
        a, b = block[:, i].ravel(), block[:, j].ravel()
        lo, hi = np.minimum(a, b).astype(np.int64), np.maximum(a, b).astype(np.int64)
        keys.append(lo * len(skeleton_id) + hi)
    pairs, counts = np.unique(np.concatenate(keys), return_counts=True)
    return pairs // len(skeleton_id), pairs % len(skeleton_id), counts


def similarity_graph(src, dst, indeg, skeleton):
    """Sparse symmetric similarity among skeleton packages, NEIGHBOURS strongest per package."""
    n = len(skeleton)
    in_skeleton = np.zeros(len(indeg), bool)
    in_skeleton[skeleton] = True
    skeleton_id = np.full(len(indeg), -1, np.int64)
    skeleton_id[skeleton] = np.arange(n)
    a, b, c = co_usage_pairs(src, dst, in_skeleton, skeleton_id)
    keep = c >= MIN_PAIR_COUNT
    a, b, c = a[keep], b[keep], c[keep]
    use = indeg[skeleton].astype(np.float64)
    strength = c * use.sum() / (use[a] * use[b])          # observed over expected co-usage
    weight = np.log1p(strength)
    # direct links between skeleton packages, at a typical similarity
    direct = in_skeleton[src] & in_skeleton[dst]
    da, db = skeleton_id[src[direct]], skeleton_id[dst[direct]]
    rows = np.r_[a, b, da, db]
    cols = np.r_[b, a, db, da]
    vals = np.r_[weight, weight, np.full(2 * len(da), np.median(weight))]
    m = sparse.coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsr()
    m.sum_duplicates()
    # keep the strongest NEIGHBOURS per row, then symmetrise
    m = m.tolil()
    for r in range(n):
        if len(m.data[r]) > NEIGHBOURS:
            top = np.argsort(m.data[r])[-NEIGHBOURS:]
            m.rows[r] = [m.rows[r][t] for t in sorted(top)]
            m.data[r] = [m.data[r][t] for t in sorted(top)]
    m = m.tocsr()
    return m.maximum(m.T).tocoo()


def clusters(sim, seed, resolution):
    g = nx.Graph()
    g.add_nodes_from(range(sim.shape[0]))
    g.add_weighted_edges_from(zip(sim.row.tolist(), sim.col.tolist(), sim.data.tolist()))
    groups = nx.community.louvain_communities(g, weight='weight', resolution=resolution, seed=seed)
    label = np.empty(sim.shape[0], np.int32)
    for i, members in enumerate(sorted(groups, key=len, reverse=True)):
        label[list(members)] = i
    return label


def force_layout(sim, iterations, seed, quiet=False):
    """ForceAtlas2-style layout in LinLog mode: degree-weighted repulsion, log attraction along
    edges, strong gravity. Repulsion is exact, in row chunks."""
    n = sim.shape[0]
    rng = np.random.default_rng(seed)
    pos = rng.normal(0, np.sqrt(n), (n, 2)).astype(np.float32)
    upper = sim.row < sim.col
    ei, ej = sim.row[upper], sim.col[upper]
    w = (sim.data[upper] / sim.data.mean()).astype(np.float32)
    mass = (1 + np.bincount(np.r_[ei, ej], minlength=n)).astype(np.float32)
    kr, kg = 2.0, 0.02
    chunk = 1024
    for it in range(iterations):
        force = np.zeros_like(pos)
        for s in range(0, n, chunk):
            d = pos[s:s + chunk, None, :] - pos[None, :, :]              # (c, n, 2)
            dist2 = (d * d).sum(-1) + 1e-2
            f = kr * mass[s:s + chunk, None] * mass[None, :] / dist2      # |F| / dist
            force[s:s + chunk] += (f[..., None] * d).sum(1)
        delta = pos[ej] - pos[ei]
        dist = np.sqrt((delta * delta).sum(1)) + 1e-6
        pull = (w * np.log1p(dist) / dist)[:, None] * delta
        np.add.at(force, ei, pull)
        np.add.at(force, ej, -pull)
        force -= kg * mass[:, None] * pos                                 # strong gravity
        step = force / mass[:, None]
        cap = 0.1 * np.sqrt(n) * (1 - it / iterations) + 0.5              # cooling
        norm = np.sqrt((step * step).sum(1, keepdims=True)) + 1e-9
        pos += step * np.minimum(1, cap / norm)
        if it % 50 == 0 and not quiet:
            log(f'layout {it}/{iterations}')
    return pos


def local_layout(sim, members, iterations, seed):
    """Positions in the unit disc for one cluster's skeleton, from its own similarity links."""
    m = len(members)
    if m == 1:
        return np.zeros((1, 2))
    if m == 2:
        return np.array([[-0.5, 0.0], [0.5, 0.0]])
    sub = sim.tocsr()[members][:, members].tocoo()
    if sub.nnz == 0:
        angle = np.linspace(0, 2 * np.pi, m, endpoint=False)
        return np.c_[np.cos(angle), np.sin(angle)] * 0.8
    xy = force_layout(sub, iterations, seed, quiet=True).astype(np.float64)
    xy -= np.median(xy, 0)
    return xy / max(np.percentile(np.sqrt((xy * xy).sum(1)), 95), 1e-9)


def link_pairs(src, dst, indeg):
    """Both directions of every link, with the weight of the far end: specific links weigh more."""
    a, b = np.r_[src, dst], np.r_[dst, src]
    return a, b, 1 / np.log2(2 + indeg[b])


def assign_clusters(n, links, cluster, placed, passes=8):
    """Give each package outside the skeleton the cluster its linked packages vote for; repeat
    so packages linked only to newly assigned ones follow. Returns the pass each joined in."""
    a, b, w = links
    n_clusters = cluster[placed].max() + 1
    joined = np.where(placed, 0, -1)
    for p in range(1, passes + 1):
        todo = ~placed[a] & placed[b]
        if not todo.any():
            break
        ta, tb, tw = a[todo], b[todo], w[todo]
        votes = sparse.coo_matrix((tw, (ta, cluster[tb])), shape=(n, n_clusters)).tocsr()
        new = np.unique(ta)
        cluster[new] = np.asarray(votes[new].argmax(axis=1)).ravel()
        placed[new] = True
        joined[new] = p
        log(f'cluster pass {p}: {len(new):,} packages')
    return joined


def disc_layout(sim, cluster, radius):
    """Centres for the cluster discs, packed greedily from the biggest: each disc goes to the free
    spot touching a placed disc that is closest to where it is drawn, the similarity-weighted
    middle of the clusters already placed (or the middle of the map when it shares nothing)."""
    k = len(radius)
    between = cluster[sim.row] != cluster[sim.col]
    meta = sparse.coo_matrix((sim.data[between], (cluster[sim.row[between]], cluster[sim.col[between]])),
                             shape=(k, k)).toarray()
    gap = 0.03 * radius.max()
    angles = np.linspace(0, 2 * np.pi, 96, endpoint=False)
    ring = np.c_[np.cos(angles), np.sin(angles)]
    centre = np.zeros((k, 2))
    order = np.argsort(-radius)
    done = [order[0]]
    for c in order[1:]:
        placed = np.array(done)
        w = meta[c, placed]
        target = (w @ centre[placed]) / w.sum() if w.sum() > 0 else np.zeros(2)
        # candidates touch one placed disc; keep those clear of every placed disc
        cand = (centre[placed, None, :] + (radius[placed, None, None] + radius[c] + gap) * ring[None]).reshape(-1, 2)
        d = np.sqrt(((cand[:, None, :] - centre[placed][None]) ** 2).sum(-1))
        free = (d >= radius[placed][None] + radius[c] + gap * 0.99).all(1)
        cand = cand[free]
        # near its similar clusters, and a little towards the middle to keep the map round
        score = np.sqrt(((cand - target) ** 2).sum(1)) + 0.35 * np.sqrt((cand ** 2).sum(1))
        centre[c] = cand[np.argmin(score)]
        done.append(c)
    return centre


def place(n, links, cluster, joined, pos, centre, radius, seed):
    """Positions for the packages outside the skeleton, in order of the pass they joined in: the
    weighted centre of their already placed links in the same cluster, jittered, inside the disc."""
    rng = np.random.default_rng(seed)
    a, b, w = links
    done = joined == 0
    for p in range(1, joined.max() + 1):
        todo = (joined[a] == p) & done[b] & (cluster[a] == cluster[b])
        ta, tb, tw = a[todo], b[todo], w[todo]
        total = np.bincount(ta, tw, n)
        cx = np.bincount(ta, tw * pos[tb, 0], n)
        cy = np.bincount(ta, tw * pos[tb, 1], n)
        count = np.bincount(ta, minlength=n)
        new = np.flatnonzero(joined == p)
        has = total[new] > 0
        c, r = centre[cluster[new]], radius[cluster[new]]
        # Packages that share their links would sit on one point; the jitter spreads them less the
        # more links pin them down. One with no placed link in its cluster goes anywhere in the disc.
        guess = np.where(has[:, None], np.c_[cx[new], cy[new]] / np.maximum(total[new], 1e-12)[:, None], c)
        spread = np.where(has, 0.18 * r / np.sqrt(np.maximum(count[new], 1)), 0.6 * r)
        pos[new] = guess + rng.normal(0, 1, (len(new), 2)) * spread[:, None]
        # Keep the disc: distance d from the centre becomes r * tanh(d / r), which leaves the
        # middle as it is and squeezes the outskirts smoothly, so the rim shows no hard edge.
        off = pos[new] - c
        dist = np.sqrt((off * off).sum(1)) + 1e-9
        pos[new] = c + off * (r * np.tanh(dist / r) / dist)[:, None]
        done[new] = True
        log(f'placement pass {p}: {len(new):,} packages')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--min-dependents', type=int, default=10, help='skeleton threshold (default 10)')
    ap.add_argument('--iterations', type=int, default=300, help='layout iterations per cluster (default 300)')
    ap.add_argument('--resolution', type=float, default=1.5,
                    help='Louvain resolution; higher gives more, smaller clusters (default 1.5)')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--preview', help='also write a PNG of the map here')
    a = ap.parse_args()

    names, src, dst, packages = load()
    n = len(names)
    indeg = np.bincount(dst, minlength=n)
    skeleton = np.flatnonzero(indeg >= a.min_dependents)
    log(f'{n:,} linked packages, {len(src):,} links, skeleton {len(skeleton):,}')

    sim = similarity_graph(src, dst, indeg, skeleton)
    log(f'similarity graph: {sim.nnz // 2:,} pairs')
    skeleton_cluster = clusters(sim, a.seed, a.resolution)
    k = skeleton_cluster.max() + 1
    log(f'{k} clusters')

    cluster = np.zeros(n, np.int32)
    placed = np.zeros(n, bool)
    cluster[skeleton], placed[skeleton] = skeleton_cluster, True
    links = link_pairs(src, dst, indeg)
    joined = assign_clusters(n, links, cluster, placed)
    log(f'{placed.sum():,} of {n:,} in a cluster')

    radius = np.sqrt(np.bincount(cluster[placed], minlength=k)).astype(np.float64)
    centre = disc_layout(sim, skeleton_cluster, radius)
    log('cluster discs placed')
    pos = np.zeros((n, 2), np.float64)
    for c in range(k):
        members = np.flatnonzero(skeleton_cluster == c)
        # the skeleton keeps to the inner part of the disc, the packages around it fill the rest
        pos[skeleton[members]] = centre[c] + local_layout(sim, members, a.iterations, a.seed) * radius[c] * 0.55
        if c % 20 == 0:
            log(f'cluster layouts: {c}/{k}')
    place(n, links, cluster, joined, pos, centre, radius, a.seed)

    # flags: 1 exposed (complete release with an advisory in any layer), 2 graph incomplete, 4 skeleton
    hits = packages[['self_hit', 'direct_hit', 'deep_hit']].fillna(0).to_numpy().sum(1) > 0
    complete = (packages['status'] == 'complete').to_numpy()
    flags = (hits & complete) * 1 + (~complete & packages['status'].notna().to_numpy()) * 2
    flags[skeleton] |= 4

    # clusters by size, the biggest CLUSTERS_NAMED keep their own id and the rest become "other"
    keep = np.flatnonzero(placed)
    sizes = np.bincount(cluster[keep])
    order = np.argsort(-sizes)
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    cid = np.where(rank[cluster] < CLUSTERS_NAMED, rank[cluster], 255).astype(np.uint8)

    xy = pos - pos[keep].mean(0)
    xy /= np.abs(xy[keep]).max()                 # discs keep their edges, so nothing is an outlier
    draw = keep[np.lexsort((indeg[keep], (flags[keep] & 4) > 0))]       # hubs drawn last, on top

    meta = {'packages': int(len(draw)), 'links': int(len(src)), 'skeleton': int(len(skeleton)),
            'exposed': int((flags[draw] & 1).sum()), 'clusters': []}
    for c in range(min(CLUSTERS_NAMED, len(order))):
        members = draw[cid[draw] == c]
        top = members[np.argsort(-indeg[members])[:4]]
        hubs = members[(flags[members] & 4) > 0]
        middle = xy[hubs if len(hubs) else members].mean(0)     # where the map puts the cluster's label
        meta['clusters'].append({
            'id': c, 'size': int(len(members)), 'exposed': int((flags[members] & 1).sum()),
            'top': [names[t] for t in top], 'x': round(float(middle[0]), 4), 'y': round(float(middle[1]), 4)})

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT/'points.bin', 'wb') as f:      # little-endian: x[n] f32, y[n] f32, cluster[n] u8, flags[n] u8
        f.write(xy[draw, 0].astype('<f4').tobytes())
        f.write(xy[draw, 1].astype('<f4').tobytes())
        f.write(cid[draw].tobytes())
        f.write(flags[draw].astype(np.uint8).tobytes())
    (OUT/'names.txt').write_text('\n'.join(names[draw]), encoding='utf-8')
    (OUT/'meta.json').write_text(json.dumps(meta, indent=1), encoding='utf-8')
    # The Explore graph's cluster colours. Run export_web.py first; rerun this after changing its --nodes.
    graph_file = OUT.parent/'graph.json'
    if graph_file.exists():
        index = pd.Series(np.arange(n), index=names)
        drawn = [node['n'] for node in json.loads(graph_file.read_text(encoding='utf-8'))['nodes']]
        known = [d for d in drawn if d in index.index and placed[index[d]] and cid[index[d]] != 255]
        (OUT/'graph_clusters.json').write_text(
            json.dumps({d: int(cid[index[d]]) for d in known}, separators=(',', ':')), encoding='utf-8')
        log(f'graph_clusters.json: {len(known):,} of {len(drawn):,} graph packages in a named cluster')
    log(json.dumps({k: v for k, v in meta.items() if k != 'clusters'}))

    if a.preview:
        preview(xy[draw], cid[draw], flags[draw], meta, a.preview)


def preview(xy, cid, flags, meta, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    palette = plt.get_cmap('tab20').colors + plt.get_cmap('Set2').colors
    colors = np.array([palette[c % len(palette)] if c != 255 else (0.8, 0.8, 0.8) for c in range(256)])
    fig, axes = plt.subplots(1, 2, figsize=(22, 11), dpi=110)
    for ax, mode in zip(axes, ['cluster', 'exposed']):
        ax.set_facecolor('white')
        if mode == 'cluster':
            ax.scatter(xy[:, 0], xy[:, 1], s=0.15, c=colors[cid], linewidths=0, alpha=0.6)
            for c in meta['clusters'][:16]:
                ax.text(c['x'], c['y'], ' / '.join(c['top'][:2]), fontsize=8, ha='center')
        else:
            hit = (flags & 1) > 0
            ax.scatter(xy[~hit, 0], xy[~hit, 1], s=0.15, c='#c8d3e0', linewidths=0)
            ax.scatter(xy[hit, 0], xy[hit, 1], s=0.3, c='#f47230', linewidths=0)
        ax.set_xlim(-1.15, 1.15)
        ax.set_ylim(-1.15, 1.15)
        ax.set_aspect('equal')
        ax.axis('off')
    fig.savefig(path, bbox_inches='tight')
    log(f'preview: {path}')


if __name__ == '__main__':
    main()
