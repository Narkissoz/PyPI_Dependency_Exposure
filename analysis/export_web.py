"""Export the data behind the web app (web/) from the local Parquet download.

  python analysis/export_web.py data/raw/2026-10-12 --driver-memory 12g

Reuses the study's stages and the extended influence measures, so every number on the site comes
from the same computation as results/. Writes into web/public/data/:

  graph.json            the top --nodes packages by PageRank and the direct dependency edges among them
  names.json            the --names most depended-on package names, for search suggestions
  packages/index.json   the shard prefixes; a package lives in the shard of the longest prefix of its name
  packages/<p>.json     one record per package with a stable release (format in web/src/data.ts;
                        a shard named like a Windows device, such as aux, is written as aux@.json),
                        including where its exposure comes from and which packages it passes it on to.
                        Those paths are inferred, with a tier of evidence on every step: see trace_parents

Everything but the paths uses the study's two releases per package; the paths also read the
dependency rows of every downloaded release (conf/study.json, download_releases), to see what the
version of a parent that a release resolves depends on.

It also stages every package-level direct edge in data/web_export/all_edges, which
analysis/cluster_map.py lays out for the ecosystem map (run it after this script).

The study's findings are not exported here: the site reads the committed CSVs in results/ directly.
"""
import argparse
import json
import shutil
import time
from collections import defaultdict
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from pyspark.sql import SparkSession, Window, functions as F

from extended import influence_measures, malicious_advisories, package_edges, with_kind
from pipeline import dependents, load_inputs, stages

ROOT = Path(__file__).resolve().parents[1]
SHARD_LIMIT = 4000       # packages per shard file before it is split by one more character
ADVISORY_LIMIT = 25      # advisory rows kept per package, highest CVSS first
TRACE_LIMIT = 8          # exposure chains kept per package, highest CVSS first
DEPENDS_LIMIT = 40       # direct dependencies listed per package, by PageRank
USERS_LIMIT = 12         # dependents (and packages exposed through it) listed per package, by PageRank
OLD_VERSIONS = 5         # older versions listed per package that pass exposure on, most used first
MAX_TRACE_LEVELS = 50    # backstop on the parent search; each (release, package, version) is traced once anyway


def package_table(s, influence, malicious):
    """One row per package's latest stable release: coverage, exposure, influence and its advisories."""
    latest = s['coverage'].where(F.col('pos') == 1).select(
        'name', 'version', 'dep_count',
        F.when(F.col('resolved') == 0, 'unresolved')
         .when(F.col('missing') > 0, 'incomplete').otherwise('complete').alias('status'))
    flags = s['flags'].where(F.col('pos') == 1).select(
        'name', 'self_hit', 'direct_hit', 'deep_hit', 'n_advisories', 'max_cvss')
    hits = with_kind(s['hits'].where(F.col('pos') == 1), malicious)
    advisories = (hits.select('name', 'advisory', 'layer', 'affected', 'affected_version', 'score', 'kind').distinct()
                  .groupBy('name').agg(F.collect_list(F.struct('advisory', 'layer', 'affected', 'affected_version',
                                                               'score', 'kind')).alias('advisories')))
    measures = influence.select('name', 'dependents', 'transitive_dependents', 'pagerank',
                                'direct_rank', 'transitive_rank', 'pagerank_rank')
    return (latest.join(flags, 'name', 'left').join(measures, 'name', 'left').join(advisories, 'name', 'left'))


def trace_targets(s):
    """Every vulnerable package version in the dependency graph of each latest complete release,
    below the release itself: its depth there, its advisory count and highest CVSS."""
    hits = s['hits'].where((F.col('pos') == 1) & F.col('layer').isin('direct', 'deep'))
    depth = (s['links'].where((F.col('pos') == 1) & (F.col('dep_system') == 'PYPI'))
             .groupBy('name', F.col('dep').alias('affected'), F.col('dep_version').alias('affected_version'))
             .agg(F.min('depth').alias('depth')))
    return (hits.groupBy('name', 'affected', 'affected_version')
            .agg(F.countDistinct('advisory').alias('advisories'), F.max('score').alias('max_score'))
            .join(depth, ['name', 'affected', 'affected_version']))


def trace_parents(spark, s, targets, edges, influence, release_deps, staging):
    """How each vulnerable package reaches a release. The dependency rows give every package in a
    release's resolved graph with its version and its shortest depth, but not which package pulled
    it in, so the chain is inferred. Working up from the vulnerable package X at version V and
    depth d in release R, a candidate parent P is a package in R's resolved graph, at the version
    Pv that R resolves, that depends on X directly. P may not be X or a package already on the
    chain below X.

    Whether P depends on X, and which X it resolves, is read from release Pv's own dependency rows
    in `release_deps` (every downloaded release, not only the two the study keeps). When Pv was not
    downloaded, the dependencies of P's latest release stand in (`edges`) and the version P
    resolves is unknown. The candidates fall in four tiers, and the first non-empty tier wins:

    1. at a depth below d, and Pv resolves X to V: the deepest, then the highest PageRank, then
       the name;
    2. at depth d or deeper, and Pv resolves X to V: the shallowest, then PageRank, then the name.
       The package that holds X at V can sit on a longer path than the shortest one deps.dev
       records: yahoo-fin resolves urllib3 1.26.20 at depth 2 through requests, but requests
       resolves urllib3 2.8.0; pyppeteer, which keeps urllib3 below 2 and comes in through
       requests-html, is itself at depth 2;
    3. at a depth below d, and Pv was not downloaded, so its version of X is unknown: the deepest,
       then PageRank, then the name;
    4. at a depth below d, and Pv resolves another version of X: the same order. This is the
       fallback that only says P could have pulled X in.

    With no candidate the chain ends there, incomplete. A chain can be longer than the vulnerable
    package's depth. Each parent comes with the version the release resolves, which its own
    parent is matched against at the next level. Each level is written to
    staging/trace_parents/level=<i> and read back, which keeps the query plan from growing. A
    (release, package, version) is traced at most once, so with every release's graph finite the
    loop ends; MAX_TRACE_LEVELS is a backstop. A chain ends at depth 1. Rows: name (the release),
    node and version (the package and the version the release resolves), parent, parent_depth,
    parent_version and tier."""
    graph_path, deps_path = staging/'trace_graph', staging/'trace_release_deps'
    frontier_path = staging/'trace_frontier'
    latest_links = s['links'].where((F.col('pos') == 1) & (F.col('dep_system') == 'PYPI'))
    (latest_links.join(targets.where(F.col('depth') > 1).select('name').distinct(), 'name', 'left_semi')
     .groupBy('name', F.col('dep').alias('parent'))
     .agg(F.min('depth').alias('parent_depth'), F.max('dep_version').alias('parent_version'))
     .write.mode('overwrite').parquet(str(graph_path)))
    graph = spark.read.parquet(str(graph_path))
    # The dependency rows of every downloaded release that some traced release resolves.
    (release_deps.where((F.col('dep_system') == 'PYPI') & (F.col('depth') >= 1))
     .select(F.col('name').alias('parent'), F.col('version').alias('parent_version'),
             F.col('dep').alias('node'), F.col('dep_version').alias('version'), 'depth')
     .join(graph.select('parent', 'parent_version').distinct(), ['parent', 'parent_version'], 'left_semi')
     .groupBy('parent', 'parent_version', 'node', 'version').agg(F.min('depth').alias('depth'))
     .write.mode('overwrite').parquet(str(deps_path)))
    parent_deps = spark.read.parquet(str(deps_path))
    known = parent_deps.select('parent', 'parent_version').distinct().withColumn('known', F.lit(True))
    direct_known = (parent_deps.where(F.col('depth') == 1).select('parent', 'parent_version', 'node')
                    .distinct().withColumn('direct_known', F.lit(True)))
    resolves = parent_deps.select('parent', 'parent_version', 'node', 'version').distinct().withColumn('same', F.lit(True))
    direct_latest = (edges.select(F.col('src').alias('parent'), F.col('dst').alias('node'))
                     .withColumn('direct_latest', F.lit(True)))
    rank = influence.select(F.col('name').alias('parent'), F.col('pagerank_rank').alias('rank'))

    is_known = F.coalesce(F.col('known'), F.lit(False))
    depends = F.when(is_known, F.coalesce(F.col('direct_known'), F.lit(False))).otherwise(
        F.coalesce(F.col('direct_latest'), F.lit(False)))
    same = F.coalesce(F.col('same'), F.lit(False))
    shallower = F.col('parent_depth') < F.col('depth')
    tier = (F.when(is_known & same & shallower, 1).when(is_known & same, 2)
            .when(~is_known & shallower, 3).when(shallower, 4))
    # deepest first, but shallowest first in tier 2
    by_depth = F.when(F.col('tier') == 2, F.col('parent_depth')).otherwise(-F.col('parent_depth'))
    best = Window.partitionBy('name', 'node', 'version').orderBy(
        'tier', by_depth, F.col('rank').asc_nulls_last(), 'parent')
    out = staging/'trace_parents'
    if out.exists():
        shutil.rmtree(out)
    # frontier: (release, package, the version the release resolves, its depth there, the
    # packages on the chains below it, itself included)
    frontier = (targets.where(F.col('depth') > 1)
                .groupBy('name', F.col('affected').alias('node'), F.col('affected_version').alias('version'))
                .agg(F.max('depth').alias('depth'))
                .withColumn('below', F.array('node')))
    level = 0
    while True:
        frontier.write.mode('overwrite').parquet(str(frontier_path))
        frontier = spark.read.parquet(str(frontier_path))
        if not frontier.take(1):
            break
        if level == MAX_TRACE_LEVELS:
            print(f'warning: trace stopped at {MAX_TRACE_LEVELS} levels with '
                  f'{frontier.count():,} packages left; their chains are marked incomplete', flush=True)
            break
        level += 1
        (frontier.join(graph, 'name').where(~F.array_contains('below', F.col('parent')))
         .join(known, ['parent', 'parent_version'], 'left')
         .join(direct_known, ['parent', 'parent_version', 'node'], 'left')
         .join(direct_latest, ['parent', 'node'], 'left')
         .where(depends)
         .join(resolves, ['parent', 'parent_version', 'node', 'version'], 'left')
         .withColumn('tier', tier).where(F.col('tier').isNotNull())
         .join(rank, 'parent', 'left')
         .withColumn('k', F.row_number().over(best)).where(F.col('k') == 1)
         .select('name', 'node', 'version', 'parent', 'parent_depth', 'parent_version', 'tier', 'below')
         .write.mode('overwrite').parquet(str(staging/'trace_chosen')))
        chosen = spark.read.parquet(str(staging/'trace_chosen'))
        chosen.drop('below').write.mode('overwrite').parquet(str(out/f'level={level}'))
        traced = spark.read.parquet(str(out)).select('name', 'node', 'version')
        # The parents to trace next, without any this release has traced already, so the loop
        # ends even where a tier-2 parent is no shallower than its child.
        frontier = (chosen.where(F.col('parent_depth') > 1)
                    .groupBy('name', F.col('parent').alias('node'), F.col('parent_version').alias('version'))
                    .agg(F.max('parent_depth').alias('depth'),
                         F.array_distinct(F.flatten(F.collect_list('below'))).alias('below'))
                    .withColumn('below', F.array_union('below', F.array('node')))
                    .join(traced, ['name', 'node', 'version'], 'left_anti'))
        tiers = dict(chosen.groupBy('tier').count().collect())
        print(f'trace level {level}: {chosen.count():,} parents found, by tier '
              + ', '.join(f'{t}: {tiers.get(t, 0):,}' for t in (1, 2, 3, 4)), flush=True)


def exposure_traces(staging, latest):
    """From the staged trace tables, per package:
    up       its exposure chains, each a list of hops (name, version the release resolves, 1 if that
             is the package's latest version, the tier trace_parents chose it by as the parent of
             the next hop; 1 for the vulnerable package), from its direct dependency down to the
             vulnerable one
    spread   {version: releases whose chain runs through that version of the package}
    direct   {version: those of them that depend on the package directly}
    The chains, and so spread and direct (the site's "passes it on" counts), rest on the parents
    trace_parents inferred; the tiers say how firmly. A hop's parent is looked up by the package
    and the version the release resolves. A chain can be longer than the vulnerable package's
    depth. It is complete when it reaches a package at depth 1; it stops, incomplete, where no
    parent was found or the next parent is already on the chain."""
    targets = pq.read_table(staging/'trace_targets').to_pandas()
    parents = pq.read_table(staging/'trace_parents').to_pandas()
    parent_of = {(n, c, cv): (p, d, v, int(t)) for n, c, cv, p, d, v, t in
                 parents[['name', 'node', 'version', 'parent', 'parent_depth', 'parent_version', 'tier']]
                 .itertuples(index=False)}
    up = defaultdict(list)
    spread, direct = defaultdict(lambda: defaultdict(set)), defaultdict(lambda: defaultdict(set))
    for root, affected, version, advisories, score, depth in targets[
            ['name', 'affected', 'affected_version', 'advisories', 'max_score', 'depth']].itertuples(index=False):
        hops, node, node_version, level = [(affected, version, 1)], affected, version, depth
        on_chain = {affected}
        while level > 1:
            nxt = parent_of.get((root, node, node_version))
            if nxt is None or nxt[0] in on_chain:
                break
            node, level, node_version, tier = nxt
            on_chain.add(node)
            hops.append((node, node_version, tier))
        hops.reverse()                        # first the package the release depends on, last the vulnerable one
        complete = level <= 1
        chain = [[n, v, 1 if latest.get(n) == v else 0, t] for n, v, t in hops]
        up[root].append((affected, version, int(advisories), None if pd.isna(score) else float(score), chain, complete))
        for i, (name, v, _) in enumerate(hops):
            spread[name][v].add(root)
            if i == 0 and complete:
                direct[name][v].add(root)
    return up, spread, direct


def neighbours(staging, rank):
    """Direct dependencies and top dependents of every package, by PageRank."""
    edges = pq.read_table(staging/'all_edges').to_pandas()
    edges['src_rank'] = edges['src'].map(rank).fillna(10**9)
    edges['dst_rank'] = edges['dst'].map(rank).fillna(10**9)
    deps = edges.sort_values(['src', 'dst_rank', 'dst']).groupby('src')['dst'].agg(list).to_dict()
    users = (edges.sort_values(['dst', 'src_rank', 'src']).groupby('dst').head(USERS_LIMIT)
             .groupby('dst')['src'].agg(list).to_dict())
    return deps, users, edges


def record(row):
    """A package row as a compact JSON object; the keys are documented in web/src/data.ts."""
    advisories = sorted(row['advisories'] or [], key=lambda a: (-(a['score'] or -1), a['advisory'], a['layer']))
    out = dict(n=row['name'], v=row['version'], s=row['status'], d=row['dep_count'])
    if row['dependents'] is not None:
        # Packages reached only below the direct layer have dependents but no PageRank: the PageRank
        # graph is built from direct edges of latest releases only.
        has_rank = row['pagerank'] is not None
        out.update(dd=row['dependents'], td=row['transitive_dependents'],
                   r=[row['direct_rank'], row['transitive_rank'], row['pagerank_rank'] if has_rank else None])
        if has_rank:
            out['pr'] = round(row['pagerank'], 8)
    if row['status'] == 'complete':
        out['e'] = [row['self_hit'], row['direct_hit'], row['deep_hit']]
    if advisories:
        out['a'] = [[a['advisory'], a['layer'], a['affected'], a['affected_version'], a['score'],
                     1 if a['kind'] == 'malicious' else 0] for a in advisories[:ADVISORY_LIMIT]]
        out['na'] = row['n_advisories']
        if len(advisories) > ADVISORY_LIMIT:
            out['more'] = len(advisories) - ADVISORY_LIMIT
    return out


def add_links(out, deps, users, up, spread, direct, rank):
    """Neighbours and exposure trace of one package record (keys documented in web/src/data.ts)."""
    name = out['n']
    if name in deps:
        out['dp'] = deps[name][:DEPENDS_LIMIT]
        if len(deps[name]) > DEPENDS_LIMIT:
            out['dpn'] = len(deps[name])
    if name in users:
        out['ub'] = users[name]
    if name in up:
        chains = sorted(up[name], key=lambda t: (-(t[3] if t[3] is not None else -1), -t[2], t[0]))
        out['t'] = [[a, v, n, s, chain, 1 if complete else 0] for a, v, n, s, chain, complete in chains[:TRACE_LIMIT]]
        if len(chains) > TRACE_LIMIT:
            out['tm'] = len(chains) - TRACE_LIMIT
    if name in spread:
        # A release resolves one version of each package, so the latest and older groups do not overlap.
        by_version = spread[name]
        new = by_version.get(out['v'], set())
        old = {v: r for v, r in by_version.items() if v != out['v']}
        old_all = set().union(*old.values()) if old else set()
        top = lambda rs: sorted(rs, key=lambda r: (rank.get(r, 10**9), r))[:USERS_LIMIT]
        out['o'] = dict(
            l=[len(new), len(direct[name].get(out['v'], ()))],
            ol=[len(old_all), sum(len(r) for v, r in direct[name].items() if v != out['v'])],
            tl=top(new), to=top(old_all),
            ov=[[v, len(r)] for v, r in sorted(old.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:OLD_VERSIONS]])


def shard(names, prefix=''):
    """Split names by successive characters until each shard holds at most SHARD_LIMIT names.
    Returns {prefix: [names]}. A name equal to the prefix stays in that prefix's shard."""
    if len(names) <= SHARD_LIMIT and prefix:
        return {prefix: names}
    groups = defaultdict(list)
    for name in names:
        groups[name[:len(prefix) + 1]].append(name)
    shards = {}
    for key, members in groups.items():
        shards.update({key: members} if key == prefix else shard(members, key))
    return shards


# Windows cannot create files with these names, whatever the extension, so such a shard gets an '@'.
WINDOWS_RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}


def shard_file(prefix):
    """File name of a shard; keep in step with shardFile in web/src/data.ts."""
    return f'{prefix or "_"}{"@" if prefix in WINDOWS_RESERVED else ""}.json'


def write_json(path, value):
    path.write_text(json.dumps(value, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('raw', help='extract.py output folder, e.g. data/raw/2026-10-12')
    ap.add_argument('--output', type=Path, default=ROOT/'web/public/data', help='default: web/public/data')
    ap.add_argument('--nodes', type=int, default=2000,
                    help='packages in the graph, by PageRank (default 2000; --from-staging is enough to change it)')
    ap.add_argument('--names', type=int, default=20000, help='names offered as search suggestions (default 20000)')
    ap.add_argument('--driver-memory', help='Spark driver memory such as 12g')
    ap.add_argument('--from-staging', action='store_true',
                    help='skip Spark and rebuild the JSON from the last run in data/web_export')
    a = ap.parse_args()
    cfg = json.loads((ROOT/'conf/study.json').read_text())
    builder = SparkSession.builder.appName('PyPI exposure, web export').config('spark.sql.session.timeZone', 'UTC')
    if a.driver_memory:
        builder = builder.config('spark.driver.memory', a.driver_memory)
    start = time.perf_counter()
    staging = ROOT/'data/web_export'
    if not a.from_staging:
        spark = builder.getOrCreate()
        try:
            tables = load_inputs(spark, a.raw, cfg['study_releases'])
            s = stages(spark, tables, cfg['study_releases'])
            influence, summary = influence_measures(s['links'], dependents(s['links']), cfg)
            print(f'PageRank: {summary["iterations"]} iterations, converged={summary["converged"]}', flush=True)
            malicious = malicious_advisories(tables['advisories'], s['aliases'])
            package_table(s, influence, malicious).write.mode('overwrite').parquet(str(staging/'packages'))
            all_edges = package_edges(s['links'])
            all_edges.write.mode('overwrite').parquet(str(staging/'all_edges'))   # for cluster_map.py
            all_edges = spark.read.parquet(str(staging/'all_edges'))
            trace_targets(s).write.mode('overwrite').parquet(str(staging/'trace_targets'))
            targets = spark.read.parquet(str(staging/'trace_targets'))
            # Only the chains read every downloaded release, to see what a parent's own version depends on.
            release_deps = load_inputs(spark, a.raw, cfg['download_releases'])['dependencies']
            trace_parents(spark, s, targets, all_edges, influence, release_deps, staging)
        finally:
            spark.stop()

    rows = pq.read_table(staging/'packages').to_pylist()
    records = {row['name']: record(row) for row in rows}
    rank = {row['name']: row['pagerank_rank'] for row in rows if row['pagerank_rank'] is not None}
    deps, users, all_edges = neighbours(staging, rank)
    up, spread, direct = exposure_traces(staging, {n: r['v'] for n, r in records.items()})
    for r in records.values():
        add_links(r, deps, users, up, spread, direct, rank)
    print(f'{len(records):,} packages read after {time.perf_counter() - start:.0f}s; '
          f'{len(up):,} with exposure chains, {len(spread):,} passing exposure on', flush=True)

    out = a.output
    if (out/'packages').exists():
        shutil.rmtree(out/'packages')
    (out/'packages').mkdir(parents=True)
    shards = shard(sorted(records))
    for prefix, names in shards.items():
        write_json(out/'packages'/shard_file(prefix), [records[n] for n in names])
    write_json(out/'packages'/'index.json', sorted(shards))

    graph_names = sorted((r for r in records.values() if r.get('pr') and r['r'][2] <= a.nodes),
                         key=lambda r: r['r'][2])
    drawn = {r['n'] for r in graph_names}
    # A top package without a stable release has no record, so edges to it are left out too.
    edge_rows = all_edges.loc[all_edges['src'].isin(drawn) & all_edges['dst'].isin(drawn), ['src', 'dst']]
    write_json(out/'graph.json', dict(
        nodes=[{k: r[k] for k in ('n', 'v', 's', 'd', 'dd', 'td', 'pr', 'r', 'e', 'na') if k in r}
               for r in graph_names],
        links=[{'source': src, 'target': dst} for src, dst in edge_rows.itertuples(index=False)]))
    popular = sorted((r for r in records.values() if r.get('td')), key=lambda r: (-r['td'], r['n']))
    write_json(out/'names.json', [r['n'] for r in popular[:a.names]])
    print(json.dumps(dict(packages=len(records), shards=len(shards), graph_nodes=len(graph_names),
                          graph_links=len(edge_rows), seconds=round(time.perf_counter() - start, 1))))


if __name__ == '__main__':
    main()
