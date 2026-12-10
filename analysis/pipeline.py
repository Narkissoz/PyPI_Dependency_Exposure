"""The study written with the Spark DataFrame API.

It mirrors analysis/views.json and analysis/outputs.json step by step, so both engines of
run_spark.py, and the BigQuery script built from the same SQL, give the same tables.
results(spark, tables, cfg) returns the 18 result tables of results/ as DataFrames.
"""
from functools import reduce

from pyspark.sql import Window, functions as F

from aliases import canonicalize

TABLES = ['versions', 'dependencies', 'annotations', 'advisories', 'repos']
CONTROL_PACKAGES = ['toml', 'defusedxml', 'pytz-deprecation-shim']
SCORE_SIGNALS = ['scale_degree', 'exposed', 'scale_severity', 'deprecated']


def flag(condition):
    """1 where condition holds, else 0; NULL counts as false, like CASE WHEN ... THEN 1 ELSE 0 END."""
    return F.when(condition, 1).otherwise(0)


def rows():
    return F.count(F.lit(1))


def whole():
    """A window over all rows, like OVER()."""
    return Window.rowsBetween(Window.unboundedPreceding, Window.unboundedFollowing)


def load_inputs(spark, raw, releases):
    """Read the five extract.py tables. The dependencies table is cut to the roots of the
    `releases` highest stable versions per package, as in the study's own dependencies query."""
    tables = {t: spark.read.parquet(f'{str(raw).rstrip("/")}/{t}') for t in TABLES}
    top = (tables['versions'].where(F.col('stable') & F.col('ordinal').isNotNull())
           .withColumn('rank', F.dense_rank().over(Window.partitionBy('name').orderBy(F.col('ordinal').desc())))
           .where(F.col('rank') <= releases).select('name', 'version'))
    tables['dependencies'] = tables['dependencies'].join(top, ['name', 'version'], 'left_semi')
    return tables


def alias_map(spark, advisories):
    """One canonical advisory ID and the highest CVSS per group of linked aliases (25k records, on the driver)."""
    records = advisories.select('source', 'id', 'aliases', 'cvss').collect()
    return spark.createDataFrame(canonicalize(records), 'source string, id string, canonical string, score double')


def select_roots(versions, releases=2):
    """ranked and roots: number stable versions per package from the highest ordinal (pos 1 is the
    highest) and keep the top `releases`; the study keeps two."""
    ranked = (versions.where(F.col('stable') & F.col('ordinal').isNotNull())
              .withColumn('pos', F.row_number().over(
                  Window.partitionBy('name').orderBy(F.col('ordinal').desc(), 'version'))))
    roots = (ranked.where(F.col('pos') <= releases)
             .withColumn('resolved', flag(F.col('processed') & ~F.col('error'))))
    return ranked, roots


def resolve_links(roots, dependencies, versions):
    """links and matched: dependency rows of resolved roots, and whether each target is a known PyPI version."""
    links = (roots.where(F.col('resolved') == 1).select('name', 'version', 'pos')
             .join(dependencies, ['name', 'version'])
             .where(F.col('depth').isNull() | (F.col('depth') != 0))
             .select('name', 'version', 'pos', 'dep_system', 'dep', 'dep_version', 'depth')
             .distinct())
    known = versions.select(F.col('name').alias('matched_name'), F.col('version').alias('matched_version'))
    matched = (links.join(known, (F.col('dep_system') == 'PYPI') & (F.col('dep') == F.col('matched_name'))
                          & (F.col('dep_version') == F.col('matched_version')), 'left')
               .drop('matched_version'))
    return links, matched


def check_coverage(roots, matched):
    """coverage and eligible: a root is complete when it resolved and every dependency row matched a version."""
    lookups = matched.groupBy('name', 'version').agg(
        rows().alias('dep_count'),
        F.sum(flag(F.col('matched_name').isNull() | F.col('depth').isNull() | (F.col('depth') < 1))).alias('bad'))
    coverage = (roots.join(lookups, ['name', 'version'], 'left')
                .withColumn('dep_count', F.coalesce('dep_count', F.lit(0)))
                .withColumn('missing', F.coalesce('bad', F.lit(0)))
                .drop('bad'))
    eligible = coverage.where((F.col('resolved') == 1) & (F.col('missing') == 0))
    return coverage, eligible


def tag_advisories(annotations, aliases):
    """tags: canonical advisories per package version, with the group's highest CVSS."""
    return (annotations.join(aliases, ['source', 'id'], 'left')
            .select('name', 'version',
                    F.coalesce('canonical', F.concat('source', F.lit('/'), 'id')).alias('advisory'), 'score')
            .distinct())


def find_hits(eligible, links, tags):
    """hits: advisories on a complete root itself (self) or on its direct or deeper dependencies."""
    roots = eligible.select('name', 'version', 'pos')
    own = (roots.join(tags, ['name', 'version'])
           .select('name', 'version', 'pos', F.lit('self').alias('layer'), 'advisory', 'score',
                   F.col('name').alias('affected'), F.col('version').alias('affected_version')))
    dep_tags = tags.select(F.col('name').alias('dep'), F.col('version').alias('dep_version'), 'advisory', 'score')
    inherited = (roots.join(links.select('name', 'version', 'dep', 'dep_version', 'depth'), ['name', 'version'])
                 .join(dep_tags, ['dep', 'dep_version'])
                 .select('name', 'version', 'pos',
                         F.when(F.col('depth') == 1, 'direct').otherwise('deep').alias('layer'),
                         'advisory', 'score', F.col('dep').alias('affected'),
                         F.col('dep_version').alias('affected_version')))
    return own.unionByName(inherited)


def exposure_flags(eligible, hits):
    """flags: one row per complete root with its exposure by layer, advisory count and highest CVSS."""
    layer = F.col('layer')
    return (eligible.select('name', 'version', 'pos', 'dep_count', 'deprecated')
            .join(hits.drop('pos'), ['name', 'version'], 'left')
            .groupBy('name', 'version', 'pos', 'dep_count', 'deprecated')
            .agg(F.max(flag(layer == 'self')).alias('self_hit'),
                 F.max(flag(layer == 'direct')).alias('direct_hit'),
                 F.max(flag(layer == 'deep')).alias('deep_hit'),
                 F.countDistinct('advisory').alias('n_advisories'),
                 F.max('score').alias('max_cvss'),
                 F.countDistinct(F.when(layer.isin('direct', 'deep'),
                                        F.concat('affected', F.lit('@'), 'affected_version'))).alias('n_affected_deps')))


def dependents(links):
    """degrees and degrees_ranked: distinct latest roots depending directly on each PyPI package."""
    degrees = (links.where((F.col('pos') == 1) & (F.col('depth') == 1) & (F.col('dep_system') == 'PYPI')
                           & (F.col('name') != F.col('dep')))
               .groupBy('dep').agg(F.countDistinct('name').alias('dependents'))
               .withColumnRenamed('dep', 'name'))
    return (degrees.withColumn('degree_rank', F.row_number().over(Window.orderBy(F.col('dependents').desc(), 'name')))
            .withColumn('n_targets', rows().over(whole())))


def advisory_reach(hits):
    """reach: distinct latest roots reached by each advisory through their dependencies."""
    return (hits.where((F.col('pos') == 1) & F.col('layer').isin('direct', 'deep'))
            .groupBy('advisory').agg(F.countDistinct('name').alias('reached'), F.max('score').alias('cvss')))


def release_pairs(flags, hits, newer=1, older=2):
    """pair_ids, changes and pairs: advisories added or removed between two releases of a package.
    The study compares pos 2 (previous) with pos 1 (latest); the trend analysis also compares 3 with 2,
    and so on. Columns keep the study's names: `latest` is the newer release, `previous` the older."""
    pair_ids = hits.groupBy('name', 'advisory').agg(F.max(flag(F.col('pos') == newer)).alias('latest'),
                                                    F.max(flag(F.col('pos') == older)).alias('previous'))
    changes = pair_ids.groupBy('name').agg(F.sum(flag(F.col('latest') > F.col('previous'))).alias('added'),
                                           F.sum(flag(F.col('previous') > F.col('latest'))).alias('removed'))
    kept = ['version', 'dep_count', 'n_advisories', 'n_affected_deps', 'max_cvss']
    previous = flags.where(F.col('pos') == older).select('name', *[F.col(c).alias('prev_' + c) for c in kept])
    added, removed = F.col('added'), F.col('removed')
    return (flags.where(F.col('pos') == newer).join(previous, 'name').join(changes, 'name', 'left')
            .select('name', F.col('version').alias('latest'), F.col('prev_version').alias('previous'),
                    'dep_count', F.col('prev_dep_count').alias('previous_dep_count'),
                    'n_advisories', F.col('prev_n_advisories').alias('previous_advisories'),
                    'n_affected_deps', F.col('prev_n_affected_deps').alias('previous_affected_deps'),
                    'max_cvss', F.col('prev_max_cvss').alias('previous_max_cvss'),
                    F.coalesce(added, F.lit(0)).alias('added'), F.coalesce(removed, F.lit(0)).alias('removed'),
                    F.when((added > 0) & (removed > 0), 'mixed').when(added > 0, 'introduced')
                    .when(removed > 0, 'reduced').otherwise('unchanged').alias('change_class')))


def score(weights):
    """Weighted sum of the scaled signals, added left to right as in the SQL formula."""
    return reduce(lambda total, term: total + term,
                  [F.lit(float(w)) * F.col(c) for w, c in zip(weights, SCORE_SIGNALS)])


def review_candidates(degrees_ranked, flags, repos, cfg):
    """repo_stats, candidate_signals, scaled, review and review_ranked for the most depended-on packages."""
    one_repo = F.countDistinct('repo') == 1
    repo_stats = repos.groupBy('name', 'version').agg(
        F.countDistinct('repo').alias('repo_count'),
        *[F.when(one_repo, F.max(c)).alias(c) for c in ['stars', 'forks', 'issues']])
    latest = flags.where(F.col('pos') == 1).select('name', 'version', 'n_advisories', 'max_cvss', 'deprecated')
    n = F.col('n_advisories')
    review = (degrees_ranked.where(F.col('degree_rank') <= cfg['review_candidates'])
              .join(latest, 'name', 'left')
              .join(repo_stats, ['name', 'version'], 'left')
              .select('name', 'dependents', 'degree_rank', 'n_targets', 'version', 'n_advisories', 'max_cvss',
                      'deprecated', 'repo_count', 'stars', 'forks', 'issues')
              .withColumn('scale_degree', F.lit(1.0) * F.col('dependents') / F.max('dependents').over(whole()))
              .withColumn('scale_severity', F.when(n == 0, F.lit(0.0)).otherwise(F.col('max_cvss') / 10.0))
              .withColumn('exposed', F.when(n > 0, F.lit(1.0)).when(n == 0, F.lit(0.0)))
              .withColumn('review_score', score(cfg['score_weights']['base']))
              .withColumn('alternate_score', score(cfg['score_weights']['sensitivity'])))
    review_ranked = (review.where(F.col('review_score').isNotNull())
                     .withColumn('review_rank', F.rank().over(Window.orderBy(F.col('review_score').desc())))
                     .withColumn('alternate_rank', F.rank().over(Window.orderBy(F.col('alternate_score').desc()))))
    return review, review_ranked


def single_row(**counts):
    """One row holding the row count of each DataFrame, like SELECT (SELECT COUNT(*) FROM t) AS t_rows."""
    return reduce(lambda a, b: a.crossJoin(b), [df.agg(rows().alias(name)) for name, df in counts.items()])


def stages(spark, tables, releases=2):
    """The intermediate tables shared by the study and the extended analyses, for the top `releases`
    stable versions of each package. Tables used more than once are cached."""
    versions, dependencies, annotations, advisories = (tables[t] for t in TABLES[:4])
    aliases = alias_map(spark, advisories)
    ranked, roots = select_roots(versions, releases)
    roots = roots.persist()
    links, matched = resolve_links(roots, dependencies, versions)
    links = links.persist()
    coverage, eligible = check_coverage(roots, matched)
    coverage = coverage.persist()
    tags = tag_advisories(annotations, aliases).persist()
    hits = find_hits(eligible, links, tags).persist()
    flags = exposure_flags(eligible, hits).persist()
    return dict(aliases=aliases, ranked=ranked, roots=roots, links=links, matched=matched, coverage=coverage,
                eligible=eligible, tags=tags, hits=hits, flags=flags)


def results(spark, tables, cfg):
    """The 18 result tables of the study (results/), named as in analysis/outputs.json."""
    versions, dependencies, annotations, advisories, repos = (tables[t] for t in TABLES)
    s = stages(spark, tables, cfg['study_releases'])
    aliases, ranked, roots, links, matched, coverage, tags, hits, flags = (
        s[k] for k in ['aliases', 'ranked', 'roots', 'links', 'matched', 'coverage', 'tags', 'hits', 'flags'])
    degrees_ranked = dependents(links).persist()
    reach = advisory_reach(hits)
    pairs = release_pairs(flags, hits).persist()
    review, review_ranked = review_candidates(degrees_ranked, flags, repos, cfg)
    review = review.persist()

    col = F.col
    latest_roots = roots.where(col('pos') == 1)
    latest_flags = flags.where(col('pos') == 1)
    license_expression = F.coalesce(F.when(col('licenses') != '', col('licenses')), F.lit('Missing'))
    top_percent = (col('degree_rank') - 1) * 100 < col('n_targets')
    dependency_band = (F.when(col('previous_dep_count') == 0, '0').when(col('previous_dep_count') <= 5, '1-5')
                       .when(col('previous_dep_count') <= 20, '6-20').otherwise('21+'))
    severity_band = (F.when(col('cvss').isNull(), 'Missing').when(col('cvss') >= 9, 'Critical')
                     .when(col('cvss') >= 7, 'High').when(col('cvss') >= 4, 'Medium')
                     .when(col('cvss') > 0, 'Low').otherwise('None'))
    resolved = col('resolved') == 1
    return {
        'audit': coverage.groupBy('pos').agg(
            rows().alias('selected'), F.sum('resolved').alias('resolved'),
            F.sum(flag(resolved & (col('missing') == 0))).alias('complete'),
            F.sum(flag(resolved & (col('missing') > 0))).alias('incomplete_lookup'),
            F.sum(flag(col('processed') & col('error'))).alias('failed'),
            F.sum(flag(resolved & (col('dep_count') == 0))).alias('zero_deps'),
            F.sum(flag(col('processed').isNull() | col('error').isNull())).alias('unknown_status')).orderBy('pos'),
        'inventory': versions.agg(
            rows().alias('versions'), F.countDistinct('name').alias('packages'),
            F.sum(flag(col('stable'))).alias('stable_versions'),
            F.sum(flag(col('stable').isNull() | (col('stable') & col('ordinal').isNull()))).alias('missing_selection')),
        'licenses': (latest_roots.groupBy(license_expression.alias('license_expression')).agg(rows().alias('roots'))
                     .orderBy(col('roots').desc(), 'license_expression').limit(20)),
        'profile': latest_roots.agg(
            rows().alias('roots'), F.sum('deprecated').alias('deprecated'),
            F.sum(flag(col('published').isNull())).alias('missing_publication_date'),
            F.min('published').alias('earliest_publication'), F.max('published').alias('latest_publication')),
        'advisory_join': annotations.join(aliases, ['source', 'id'], 'left').agg(
            rows().alias('annotation_rows'), F.sum(flag(col('canonical').isNull())).alias('unlinked_rows')),
        'q1_top': degrees_ranked.orderBy('degree_rank').limit(100).select('name', 'dependents', 'degree_rank'),
        'q1_concentration': degrees_ranked.agg(
            rows().alias('targets'), F.sum('dependents').alias('edges'),
            F.sum(flag(top_percent)).alias('top_targets'),
            F.sum(F.when(top_percent, col('dependents')).otherwise(0)).alias('top_edges')),
        'q2_exposure': latest_flags.agg(
            rows().alias('denominator'), F.sum('self_hit').alias('root_self'), F.sum('direct_hit').alias('direct'),
            F.sum('deep_hit').alias('deep'), F.sum(flag(col('n_advisories') > 0)).alias('any_layer')),
        'q2_overlap': (latest_flags.groupBy('self_hit', 'direct_hit', 'deep_hit').agg(rows().alias('roots'))
                       .orderBy('self_hit', 'direct_hit', 'deep_hit')),
        'q3_reach': reach.orderBy(col('reached').desc(), 'advisory'),
        'q4_changes': pairs.groupBy('change_class').agg(rows().alias('pairs')).orderBy('change_class'),
        'q4_profiles': pairs.groupBy(dependency_band.alias('previous_dependencies'), 'change_class')
                            .agg(rows().alias('pairs')),
        'q4_examples': (pairs.withColumn('example_index', F.row_number().over(Window.partitionBy('change_class').orderBy(
                            F.when(col('previous_advisories') + col('n_advisories') > 0, 0).otherwise(1), 'name')))
                        .where(col('example_index') <= 3).orderBy('change_class', 'example_index')),
        'q5_candidates': (review.join(review_ranked.select('name', 'review_rank', 'alternate_rank'), 'name', 'left')
                          .orderBy(col('review_rank').asc_nulls_last(), 'name')),
        'key_checks': single_row(
            duplicate_version_keys=versions.groupBy('name', 'version').count().where(col('count') > 1),
            tied_top_ordinals=ranked.where(col('pos') <= 2).groupBy('name', 'ordinal').count().where(col('count') > 1),
            unmatched_links=matched.where(col('matched_name').isNull()),
            observed_links=links,
            version_advisory_pairs=tags),
        'controls': (roots.where(col('name').isin(CONTROL_PACKAGES))
                     .select('name', 'version', 'pos', 'processed', 'error').orderBy('name', 'pos')),
        'severity': reach.groupBy(severity_band.alias('severity')).agg(
            rows().alias('advisories'), F.avg('reached').alias('mean_reach')),
        'volume': single_row(**{f'{name}_rows': df for name, df in [
            ('versions', versions), ('dependencies', dependencies), ('annotations', annotations),
            ('advisories', advisories), ('repos', repos), ('roots', roots), ('hits', hits), ('pairs', pairs)]}),
    }
