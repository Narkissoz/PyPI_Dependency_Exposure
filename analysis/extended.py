"""Analyses beyond the published study, run on the five-release download.

Release trend (extends Q4): exposure by release position and advisory changes between each pair
    of consecutive releases, for all complete releases and for a balanced cohort of packages whose
    five highest releases are all complete.
Influence (extends Q1): PageRank on the direct-dependency graph and transitive dependents
    (packages reaching a package at any depth), compared with the study's direct in-degree.
Influence (extends Q5): the review ranking with the reliance signal taken from each measure.
Advisory kinds (extends Q2 and Q4): exposure and release changes with malicious-package reports
    (OSV MAL- identifiers) separated from vulnerabilities in ordinary packages.
Ecosystem: PyPI versions published per month, advisories by disclosure year, and exposure of
    latest releases by the year they were published.

extended_results(spark, tables, cfg) returns these tables as DataFrames; run_extended.py writes
them to results/extended/ and checks/check_extended.py checks them against results/.
"""
from functools import reduce

from pyspark import StorageLevel
from pyspark.sql import DataFrame, Window, functions as F

from pipeline import (advisory_reach, dependents, exposure_flags, flag, release_pairs, review_candidates, rows,
                      stages, whole)

CHANGE_CLASSES = ['unchanged', 'reduced', 'introduced', 'mixed']
KINDS = ['vulnerability', 'malicious']
MEASURES = {'direct': 'dependents', 'transitive': 'transitive_dependents', 'pagerank': 'pagerank'}
TOP_K = [10, 100, 1000]
AGREEMENT_SCHEMA = ('measure_a string, measure_b string, top10_overlap long, top100_overlap long, '
                    'top1000_overlap long, spearman double, packages long')
PAGERANK_SCHEMA = ('nodes long, edges long, dangling long, damping double, iterations long, last_change double, '
                   'converged boolean, pagerank_total double')
ECOSYSTEM_SCHEMA = ('versions long, versions_with_date long, advisory_components long, malicious_advisories long, '
                    'balanced_packages long')


# Release trend -------------------------------------------------------------------------------

def balanced_names(eligible, releases):
    """Packages whose `releases` highest stable versions are all complete, so that every release
    position describes the same packages."""
    return (eligible.where(F.col('pos') <= releases)
            .groupBy('name').agg(F.countDistinct('pos').alias('complete_releases'))
            .where(F.col('complete_releases') == releases).select('name'))


def with_cohorts(df, balanced):
    """Stack df as cohort 'all' and its balanced-package rows as cohort 'balanced'."""
    return (df.withColumn('cohort', F.lit('all'))
            .unionByName(df.join(balanced, 'name', 'left_semi').withColumn('cohort', F.lit('balanced'))))


def exposure_trend(flags, balanced):
    """Share of complete releases with a known advisory, by release position (1 = highest)."""
    return (with_cohorts(flags, balanced).groupBy('cohort', 'pos').agg(
                rows().alias('roots'),
                F.sum(flag(F.col('n_advisories') > 0)).alias('exposed'),
                F.sum('self_hit').alias('root_self'), F.sum('direct_hit').alias('direct'),
                F.sum('deep_hit').alias('deep'),
                F.avg('dep_count').alias('mean_dependencies'), F.avg('n_advisories').alias('mean_advisories'))
            .withColumn('exposed_share', F.col('exposed') / F.col('roots'))
            .orderBy('cohort', 'pos'))


def change_trend(flags, hits, balanced, releases):
    """Change classes between each release and the one before it: positions 2 -> 1, 3 -> 2, ...
    The 2 -> 1 step of cohort 'all' is the study's Q4."""
    steps = [release_pairs(flags, hits, newer=k, older=k + 1)
             .withColumn('older', F.lit(k + 1)).withColumn('newer', F.lit(k))
             for k in range(1, releases)]
    pairs = reduce(DataFrame.unionByName, steps)
    return (with_cohorts(pairs, balanced).groupBy('cohort', 'older', 'newer').agg(
                rows().alias('pairs'),
                *[F.sum(flag(F.col('change_class') == c)).alias(c) for c in CHANGE_CLASSES],
                F.sum('added').alias('advisories_added'), F.sum('removed').alias('advisories_removed'))
            .withColumn('changed_share', 1.0 - F.col('unchanged') / F.col('pairs'))
            .orderBy('cohort', 'newer'))


# Influence -----------------------------------------------------------------------------------

def package_edges(links):
    """Package-level direct edges from the latest resolved releases to other PyPI packages:
    the graph whose in-degree is the study's Q1 `dependents`."""
    return (links.where((F.col('pos') == 1) & (F.col('depth') == 1) & (F.col('dep_system') == 'PYPI')
                        & (F.col('name') != F.col('dep')))
            .select(F.col('name').alias('src'), F.col('dep').alias('dst')).distinct())


def pagerank(edges, damping, max_iterations, tolerance, progress=None):
    """PageRank by power iteration over a DataFrame of (src, dst) edges.

    Each package passes `damping` of its rank in equal parts along its outgoing edges. Packages
    without outgoing edges (dangling) spread theirs over all packages, so ranks keep summing to 1.
    Iterates until the total absolute change is below `tolerance`.

    Each iteration's ranks are checkpointed, which cuts the query plan that otherwise grows by one
    join per iteration. Checkpoints are kept on local disk only: Spark cannot release them before
    the session ends, and in memory they would add up to one copy of the ranks per iteration.
    progress, if given, is called with (iteration, change) after each iteration.
    Returns (ranks[name, pagerank], summary dict).
    """
    nodes = (edges.select(F.col('src').alias('name'))
             .union(edges.select(F.col('dst').alias('name'))).distinct().persist())
    n = nodes.count()
    out_degree = edges.groupBy('src').agg(rows().alias('out_degree'))
    weighted = (edges.join(out_degree, 'src')
                .select('src', 'dst', (F.lit(1.0) / F.col('out_degree')).alias('weight')).persist())
    dangling_nodes = nodes.join(out_degree.withColumnRenamed('src', 'name'), 'name', 'left_anti').persist()
    ranks = nodes.withColumn('pagerank', F.lit(1.0 / n)).localCheckpoint(storageLevel=StorageLevel.DISK_ONLY)
    change, iteration = float('inf'), 0
    while change >= tolerance and iteration < max_iterations:
        iteration += 1
        dangling = ranks.join(dangling_nodes, 'name', 'left_semi').agg(F.sum('pagerank')).first()[0] or 0.0
        incoming = (weighted.join(ranks.withColumnRenamed('name', 'src'), 'src')
                    .groupBy('dst').agg(F.sum(F.col('pagerank') * F.col('weight')).alias('incoming'))
                    .withColumnRenamed('dst', 'name'))
        updated = (nodes.join(incoming, 'name', 'left')
                   .select('name', (F.lit((1 - damping) / n)
                                    + F.lit(damping) * (F.coalesce('incoming', F.lit(0.0)) + F.lit(dangling / n)))
                           .alias('pagerank'))
                   .localCheckpoint(storageLevel=StorageLevel.DISK_ONLY))
        change = (updated.join(ranks.withColumnRenamed('pagerank', 'previous'), 'name')
                  .agg(F.sum(F.abs(F.col('pagerank') - F.col('previous')))).first()[0])
        ranks = updated
        if progress:
            progress(iteration, change)
    summary = dict(nodes=n, edges=edges.count(), dangling=dangling_nodes.count(), damping=damping,
                   iterations=iteration, last_change=change, converged=change < tolerance,
                   pagerank_total=ranks.agg(F.sum('pagerank')).first()[0])
    return ranks, summary


def transitive_dependents(links):
    """Distinct latest resolved releases that reach each PyPI package at any depth."""
    return (links.where((F.col('pos') == 1) & (F.col('depth') >= 1) & (F.col('dep_system') == 'PYPI')
                        & (F.col('name') != F.col('dep')))
            .groupBy('dep').agg(F.countDistinct('name').alias('transitive_dependents'))
            .withColumnRenamed('dep', 'name'))


def ranked_by(df, column, rank_name):
    """Rank 1 for the largest value; ties broken by name, as the study's degree_rank."""
    return df.withColumn(rank_name, F.row_number().over(Window.orderBy(F.col(column).desc_nulls_last(), 'name')))


def average_rank(column):
    """Rank with ties sharing the mean of their positions, as Spearman's correlation needs."""
    return (F.rank().over(Window.orderBy(F.col(column).desc()))
            + (F.count(F.lit(1)).over(Window.partitionBy(column)) - 1) / 2.0)


def influence_measures(links, degrees_ranked, cfg, progress=None):
    """One row per package with its three influence measures and its rank by each, plus the
    PageRank summary."""
    p = cfg['pagerank']
    edges = package_edges(links).persist()
    ranks, summary = pagerank(edges, p['damping'], p['max_iterations'], p['tolerance'], progress)
    table = (ranks.join(degrees_ranked.select('name', 'dependents'), 'name', 'full')
             .join(transitive_dependents(links), 'name', 'full')
             .fillna(0, ['dependents', 'transitive_dependents']))
    for measure, column in MEASURES.items():
        table = ranked_by(table, column, f'{measure}_rank')
    return table.persist(), summary


def influence(table):
    """influence_top and the rows of influence_agreement.

    influence_top lists every package in the top 100 of any of the three measures. Agreement is
    computed over the study's Q1 targets (packages with at least one direct dependent)."""
    top = (table.where(reduce(lambda a, b: a | b, [F.col(f'{m}_rank') <= 100 for m in MEASURES]))
           .select('name', 'dependents', 'transitive_dependents', 'pagerank',
                   *[f'{m}_rank' for m in MEASURES]).orderBy('pagerank_rank'))
    targets = table.where(F.col('dependents') > 0)
    for column in MEASURES.values():
        targets = targets.withColumn(f'{column}_avg_rank', average_rank(column))
    targets = targets.persist()
    agreement = []
    for a, b in [('direct', 'pagerank'), ('direct', 'transitive'), ('transitive', 'pagerank')]:
        row = {'measure_a': a, 'measure_b': b}
        for k in TOP_K:
            row[f'top{k}_overlap'] = targets.where((F.col(f'{a}_rank') <= k) & (F.col(f'{b}_rank') <= k)).count()
        row['spearman'] = targets.agg(F.corr(f'{MEASURES[a]}_avg_rank', f'{MEASURES[b]}_avg_rank')).first()[0]
        row['packages'] = targets.count()
        agreement.append(row)
    return top, agreement


def review_by_measure(table, flags, repos, cfg):
    """Q5's review ranking, redone with the reliance signal taken from each influence measure.

    For each measure the candidates are the top packages by that measure, and its value scaled by
    the largest one replaces the scaled direct dependents; the other signals and the weights are
    the study's. Measure 'direct' reproduces q5_candidates."""
    ranked = []
    for measure, column in MEASURES.items():
        candidates = (table.where(F.col(column) > 0)
                      .select('name', F.col(column).alias('dependents'), F.col(f'{measure}_rank').alias('degree_rank'))
                      .withColumn('n_targets', rows().over(whole())))
        review, review_ranked = review_candidates(candidates, flags, repos, cfg)
        ranked.append(review.join(review_ranked.select('name', 'review_rank', 'alternate_rank'), 'name', 'left')
                      .select(F.lit(measure).alias('measure'), 'name',
                              F.col('dependents').cast('double').alias('influence'),
                              F.col('degree_rank').alias('influence_rank'), 'version', 'n_advisories', 'max_cvss',
                              'deprecated', F.col('scale_degree').alias('scale_influence'), 'review_score',
                              'alternate_score', 'review_rank', 'alternate_rank'))
    return reduce(DataFrame.unionByName, ranked).orderBy('measure', F.col('review_rank').asc_nulls_last(), 'name')


# Advisory kinds ------------------------------------------------------------------------------

def malicious_advisories(advisories, aliases):
    """Canonical advisories that report a malicious package rather than a vulnerability: those with
    an OSV MAL- identifier among the IDs or aliases of their records."""
    identifiers = F.concat(F.array('id'), F.coalesce('aliases', F.array().cast('array<string>')))
    return (advisories.select('source', 'id', F.explode(identifiers).alias('identifier'))
            .where(F.upper('identifier').startswith('MAL-'))
            .join(aliases, ['source', 'id']).select(F.col('canonical').alias('advisory')).distinct())


def with_kind(df, malicious):
    """Add `kind` to rows with an `advisory` column: 'malicious' or 'vulnerability'. An advisory
    missing from the advisory table keeps its source-qualified ID and is judged by that."""
    known = malicious.withColumn('listed', F.lit(True))
    is_malicious = F.col('listed') | F.col('advisory').rlike('^[^/]+/MAL-')
    return (df.join(known, 'advisory', 'left')
            .withColumn('kind', F.when(is_malicious, 'malicious').otherwise('vulnerability')).drop('listed'))


def exposure_by_kind(eligible, hits):
    """Latest complete releases exposed to any advisory (the study's Q2), to vulnerabilities only
    and to malicious-package reports only."""
    latest = eligible.where(F.col('pos') == 1)
    parts = [('all', hits)] + [(k, hits.where(F.col('kind') == k)) for k in KINDS]
    return reduce(DataFrame.unionByName, [
        exposure_flags(latest, subset).agg(
            rows().alias('roots'), F.sum(flag(F.col('n_advisories') > 0)).alias('exposed'),
            F.sum('self_hit').alias('root_self'), F.sum('direct_hit').alias('direct'),
            F.sum('deep_hit').alias('deep'))
        .select(F.lit(kind).alias('kind'), '*') for kind, subset in parts]
    ).withColumn('exposed_share', F.col('exposed') / F.col('roots'))


def changes_by_kind(eligible, hits):
    """The study's Q4 change classes for the latest release pair, counting all advisories (the
    study) and vulnerabilities only."""
    parts = [('all', hits), ('vulnerability', hits.where(F.col('kind') == 'vulnerability'))]
    return reduce(DataFrame.unionByName, [
        release_pairs(exposure_flags(eligible, subset), subset).agg(
            rows().alias('pairs'),
            *[F.sum(flag(F.col('change_class') == c)).alias(c) for c in CHANGE_CLASSES],
            F.sum('added').alias('advisories_added'), F.sum('removed').alias('advisories_removed'))
        .select(F.lit(kind).alias('kind'), '*') for kind, subset in parts])


# Ecosystem -----------------------------------------------------------------------------------

def releases_by_month(versions):
    """Versions with a publication date, per UTC month, and packages whose first dated version fell in it."""
    dated = versions.where(F.col('published').isNotNull()).withColumn('month', F.date_format('published', 'yyyy-MM'))
    first = (dated.groupBy('name').agg(F.min('published').alias('first'))
             .groupBy(F.date_format('first', 'yyyy-MM').alias('month')).agg(rows().alias('new_packages')))
    return (dated.groupBy('month').agg(rows().alias('versions'), F.sum(flag(F.col('stable'))).alias('stable_versions'),
                                       F.countDistinct('name').alias('active_packages'))
            .join(first, 'month', 'left').fillna(0, ['new_packages']).orderBy('month'))


def advisory_components(advisories, aliases, reach):
    """One row per canonical advisory: earliest disclosure, highest CVSS and latest-release reach."""
    return (advisories.select('source', 'id', 'disclosed').join(aliases, ['source', 'id'])
            .groupBy(F.col('canonical').alias('advisory'))
            .agg(F.min('disclosed').alias('disclosed'), F.max('score').alias('cvss'))
            .join(reach.select('advisory', 'reached'), 'advisory', 'left'))


def advisories_by_year(components):
    """Canonical advisories by year of first disclosure, with severity and downstream reach, and how
    many of them are malicious-package reports."""
    return (components.groupBy(F.year('disclosed').alias('year')).agg(
                rows().alias('advisories'), F.count('cvss').alias('scored'), F.avg('cvss').alias('mean_cvss'),
                F.sum(flag(F.col('cvss') >= 7)).alias('high_or_critical'),
                F.sum(flag(F.col('reached') > 0)).alias('reaching_latest_roots'),
                F.sum(F.coalesce('reached', F.lit(0))).alias('total_reach'),
                F.sum(flag(F.col('kind') == 'malicious')).alias('malicious'),
                F.sum(flag((F.col('kind') == 'malicious') & (F.col('reached') > 0))).alias('malicious_reaching'))
            .orderBy(F.col('year').asc_nulls_last()))


def exposure_by_age(flags, roots):
    """Complete latest releases by the year they were published, with the share carrying an advisory."""
    published = roots.where(F.col('pos') == 1).select('name', 'published')
    return (flags.where(F.col('pos') == 1).join(published, 'name')
            .groupBy(F.year('published').alias('release_year')).agg(
                rows().alias('roots'), F.sum(flag(F.col('n_advisories') > 0)).alias('exposed'),
                F.avg('dep_count').alias('mean_dependencies'))
            .withColumn('exposed_share', F.col('exposed') / F.col('roots'))
            .orderBy(F.col('release_year').asc_nulls_last()))


# All tables ----------------------------------------------------------------------------------

def one_table(spark, records, schema):
    """A small DataFrame from dicts, columns in the order of the DDL schema."""
    names = [field.strip().split()[0] for field in schema.split(',')]
    return spark.createDataFrame([tuple(r[n] for n in names) for r in records], schema)


def extended_results(spark, tables, cfg, progress=None):
    """The extended tables, named as the CSV files in results/extended/. progress receives
    (iteration, change) after each PageRank iteration."""
    releases = cfg['download_releases']
    versions, advisories = tables['versions'], tables['advisories']
    s = stages(spark, tables, releases)
    balanced = balanced_names(s['eligible'], releases).persist()
    degrees_ranked = dependents(s['links']).persist()
    reach = advisory_reach(s['hits']).persist()
    table, summary = influence_measures(s['links'], degrees_ranked, cfg, progress)
    top, agreement = influence(table)
    malicious = malicious_advisories(advisories, s['aliases']).persist()
    hits = with_kind(s['hits'], malicious).persist()
    components = with_kind(advisory_components(advisories, s['aliases'], reach), malicious).persist()
    ecosystem = dict(
        versions=versions.count(),
        versions_with_date=versions.where(F.col('published').isNotNull()).count(),
        advisory_components=components.count(),
        malicious_advisories=malicious.count(),
        balanced_packages=balanced.count())
    return {
        'trend_exposure': exposure_trend(s['flags'], balanced),
        'trend_changes': change_trend(s['flags'], s['hits'], balanced, releases),
        'influence_top': top,
        'influence_agreement': one_table(spark, agreement, AGREEMENT_SCHEMA),
        'pagerank_summary': one_table(spark, [summary], PAGERANK_SCHEMA),
        'review_by_measure': review_by_measure(table, s['flags'], tables['repos'], cfg),
        'exposure_by_kind': exposure_by_kind(s['eligible'], hits),
        'changes_by_kind': changes_by_kind(s['eligible'], hits),
        'releases_by_month': releases_by_month(versions),
        'advisories_by_year': advisories_by_year(components),
        'exposure_by_age': exposure_by_age(s['flags'], s['roots']),
        'ecosystem_summary': one_table(spark, [ecosystem], ECOSYSTEM_SCHEMA),
    }
