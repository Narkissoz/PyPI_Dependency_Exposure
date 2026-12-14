# Vulnerability Exposure in the PyPI Dependency Network

CS-GY 6513-E Big Data, Fall 2026. Guoqing Yu, Huiping Zhou and Haohan Liang.

## Read or present

`FINDINGS.md` states the current conclusions of the study and the extended analyses in plain text, with the numbers behind each. Each CSV under `results/` is an observed result from the team project.

The web app in `web/` lets you explore the results: charts of the findings, the dependency graph with each package's exposure traced, and an ecosystem map. See [Web app](#web-app) to run it.

`figures/deck/` holds one slide-sized figure per finding for the presentation. `python deck_figures.py` redraws them from `results/`.

`report/Final_Report.pdf` and `report/Presentation.pdf` are the earlier report and slides. They describe the BigQuery study (Q1 to Q5), the snapshot cohort and its limitations, but predate the Spark runs and the extended analyses; their statement that Spark was not run no longer holds.

## Repository layout

| Path | Contents |
| --- | --- |
| `sql/`, `build_bigquery.py` | The BigQuery study: per-table queries and the compiled script `sql/full_study.sql` |
| `extract.py` | Downloads the five input tables from BigQuery to local Parquet |
| `analysis/pipeline.py`, `analysis/run_spark.py` | The study in Spark (DataFrame engine; `views.json` and `outputs.json` hold the Spark SQL engine) |
| `analysis/extended.py`, `analysis/run_extended.py` | Extended analyses on five releases per package |
| `analysis/benchmark.py` | Spark run time by number of cores |
| `analysis/aliases.py`, `analysis/unpack.py` | Advisory alias merging; unpacking the archived BigQuery export |
| `checks/` | Validation: pilot replays, download verification, Spark vs BigQuery comparison, extended checks, Stage 1 registry control |
| `tests/` | Offline unit tests on a synthetic snapshot |
| `results/`, `results/extended/`, `results/benchmark/` | Result tables of the study, the extended analyses and the benchmark |
| `figures.py`, `Analysis.ipynb`, `figures/` | The four study charts |
| `deck_figures.py`, `figures/deck/` | One slide-sized figure per finding, for the presentation |
| `web/`, `analysis/export_web.py`, `analysis/cluster_map.py` | The interactive site and the scripts that export its data |
| `conf/study.json` | Snapshot, release counts, PageRank and scoring parameters |

## Reproduce the delivered findings

1. In BigQuery Studio select project `pypi-dep-exposure-6513`, US data location, GoogleSQL. `sql/full_study.sql` is the exact analysis script. The UTC snapshot is 2026-10-12 21:01:01.783976. The script verifies this timestamp, builds temporary tables and returns one row of serialized records per result table. Inspect the source-query estimates and set maximum bytes billed before executing. The recorded run used a 50,000,000,000-byte cap. Multi-statement estimates do not cover subsequent temporary tables reliably.
2. The archived download is `results/bigquery_export.csv`. Run `python analysis/unpack.py` to recover the individual tables. This step and the validation below work offline with Python 3.10+.
3. Run `python checks/check_results.py`. It independently selects stable releases for nine cases, joins exact dependency versions, merges advisory aliases and verifies added and removed sets against the full study. It also reconciles overlap cells, paired comparisons and the severity table. `checks/pilot.sql` and `checks/pilot_export.csv` are the actual query and frozen source. `checks/stage1/` includes the independent registry records and their three BigQuery results.
4. Run `python figures.py` with pandas, numpy and matplotlib, or use `Analysis.ipynb` from the project root. The four charts are also supplied as PNG files.
5. `python build_bigquery.py` rebuilds the analysis script from its query fragments, ordered views and scoring configuration. Update both the verified timestamp and snapshot check when intentionally adapting the study to another date.

## Spark and Parquet path

The study tables in `results/` were computed in BigQuery and checked with an independent Python replay of nine packages. The Spark path below recomputes all of them from a local Parquet download and matches them exactly. (The earlier report has no Spark results because its environment blocked the Python-to-JVM socket.) `python checks/replay_spark.py` runs the archived nine-package sample on Spark and verifies its four change classes; it reproduces `checks/pilot_pairs.csv` with PySpark 4.3.0 on Java 21.

### Download the inputs as local Parquet

1. In a Python 3.10+ environment managed however you prefer, run `pip install -r requirements.txt`. Spark also needs a Java 17+ JDK with `JAVA_HOME` set.
2. Authenticate with an account that can run BigQuery jobs in the team project: install the Google Cloud CLI and run `gcloud auth application-default login`.
3. `python extract.py` looks up the snapshot and prints dry-run estimates for the five queries without downloading anything.
4. `python extract.py --out data/raw` runs the same five queries as the full study (`sql/versions.sql`, `annotations`, `dependencies`, `advisories`, `repos`) and streams each result through the BigQuery Storage Read API into `data/raw/2026-10-12/<table>/part-NNNNN.parquet`. `manifest.json` in that folder records rows, file checksums, job IDs and bytes billed per table. If a run stops, rerun the same command: finished tables are skipped and the interrupted one starts over. `--tables dependencies repos` downloads a subset. The dependencies table keeps the five highest stable releases per package (`download_releases` in `conf/study.json`, override with `--releases N`), while the full study used the highest two (`study_releases`), so later analyses can compare more release pairs. The five-release download is about 1 GB, with 41,106,533 dependency rows.
5. `python checks/verify_download.py data/raw/2026-10-12` checks the files against the manifest. Row counts for versions, annotations, advisories and repos must equal `results/volume.csv` from the full study. The dependencies count is compared with `results/volume.csv` for a two-release download and with `checks/expected_counts.json` for five, so every teammate's copy is identical.

`data/` is ignored by git. Run the offline tests with `python -m unittest discover -s tests`. They cover the download and verification code and, given PySpark and a JDK, both Spark engines and the extended analyses.

### Spark

`analysis/run_spark.py` runs the full study on the downloaded tables. It writes one CSV per result table into a new folder, with the same names and columns as `results/`, plus `runtime.json` with the time spent per table. `checks/compare_results.py` then compares every table with the BigQuery results:

```
python analysis/run_spark.py data/raw/2026-10-12 data/spark/dataframe --driver-memory 12g
python checks/compare_results.py data/spark/dataframe
```

`--engine` selects the implementation. `dataframe` (the default) runs `analysis/pipeline.py`, which is written with the DataFrame API. `sql` runs the Spark SQL in `analysis/views.json` and `analysis/outputs.json`; `build_bigquery.py` compiles the same SQL into `sql/full_study.sql`. Both engines read only the dependencies of the two releases the study compares, even from a five-release download. `--driver-memory` and `--master` (for example `local[8]`) apply when the script is started with `python`; with `spark-submit`, pass these options to `spark-submit` itself.

Local mode needs only the pip package and a JDK. If Spark warns that the hostname resolves to a loopback address, as it does on WSL, set `SPARK_LOCAL_IP=127.0.0.1`. `python extract.py --write-to gs://BUCKET/FRESH_PREFIX` can still export the inputs into a bucket instead, for example for Dataproc.

On 2026-12-10 both engines reproduced all 18 tables of `results/`, using Spark 4.3.0 in local mode with 32 cores and a 12 GB driver. The DataFrame engine took 70 seconds and the SQL engine 67 seconds; each figure is a single run. (The first runs, on 2026-11-22 with a 16 GB driver, took 100 and 82 seconds.)

### Extended analyses

`analysis/extended.py` goes beyond the published study, using all five downloaded releases per package. It reuses the study's DataFrame steps, so the selection, coverage and advisory rules are the same:

```
python analysis/run_extended.py data/raw/2026-10-12 --driver-memory 12g
python checks/check_extended.py
```

The first command writes the tables below to `results/extended/`, which is tracked in git so they can be read without Spark. The second checks the parts that overlap the study: the latest release pair must reproduce Q4, the latest exposure Q2, the direct dependents Q1 and the review ranking by direct dependents Q5. It also checks that PageRank converged and sums to 1, that exposure split by advisory kind is consistent with the total, and that the ecosystem tables add up to the inventory. The full run took 193 seconds on the setup above, including 78 PageRank iterations.

- **Release trend** (`trend_exposure`, `trend_changes`): exposure by release position (1 is the highest stable release) and advisory changes between each release and the one before it. Cohort `all` uses every complete release. Cohort `balanced` keeps only packages whose five highest releases are all complete, so every position describes the same 319,629 packages.
- **Influence** (`influence_top`, `influence_agreement`, `pagerank_summary`): PageRank on the study's direct-dependency graph of latest releases (damping 0.85; packages without dependencies spread their rank evenly), and transitive dependents, meaning latest releases that reach a package at any depth. These are compared with the study's direct dependents by top-k overlap and Spearman correlation over the 91,950 Q1 targets.
- **Review sensitivity** (`review_by_measure`): Q5's review score recomputed three times, taking the candidates and the reliance signal from direct dependents (which reproduces `q5_candidates`), transitive dependents or PageRank. The other signals and the weights are the study's.
- **Advisory kinds** (`exposure_by_kind`, `changes_by_kind`): Q2's exposure and Q4's change classes recomputed with malicious-package reports separated from vulnerabilities. A canonical advisory counts as a malicious-package report when one of its records has an OSV `MAL-` ID or alias.
- **Ecosystem** (`releases_by_month`, `advisories_by_year`, `exposure_by_age`, `ecosystem_summary`): versions published per month, canonical advisories by year of first disclosure with their severity and reach, and the exposure of complete latest releases by the year they were published.

### Scaling benchmark

`analysis/benchmark.py` times the study's Spark run with different numbers of local cores. Each run is a separate `run_spark.py` process with master `local[N]`; its tables are checked with `compare_results.py` and then deleted:

```
python analysis/benchmark.py data/raw/2026-10-12 --cores 1 2 4 8 16 32 --driver-memory 12g
```

It writes `results/benchmark/scaling.csv` (Spark and wall-clock seconds, speedup and parallel efficiency against the fewest cores, whether all tables matched) and `results/benchmark/environment.json`. `--engines dataframe sql` times both engines and `--repeat` runs each setting more than once.

On 2026-12-10 the DataFrame engine took 386 seconds on 1 core, 219 on 2, 133 on 4, 86 on 8, 69 on 16 and 66 on 32 (WSL 2, 32 logical CPUs, 23.5 GB of memory, 12 GB driver; one run each). Every run reproduced all 18 tables. The speedup is 4.5 times on 8 cores and levels off at about 6 times beyond 16 cores; the runs were not profiled to see which steps stop scaling.

## Web app

`web/` is a static site with three views: the findings as charts, read from the committed CSVs in `results/`; an explorable dependency graph of the 2,000 most central packages by PageRank, with a lookup for any PyPI package that shows where its exposure comes from and which packages it passes it on to; and an ecosystem map of every linked package, grouped into clusters of packages used together.

The exposure paths in the lookup are inferred. deps.dev lists every package in a release's resolved graph with its version and shortest depth, but not which package pulled each one in, so `analysis/export_web.py` works up from the vulnerable package and picks each parent by the evidence available, in four tiers: (1) a shallower package whose own resolved release has the same version of the child; (2) the same, from a package at the same depth or deeper, since the real path can be longer than the shortest one; (3) a shallower package whose resolved release was not downloaded, so its version of the child is unknown; (4) a shallower package that resolves another version, picked by PageRank. Steps from tiers 3 and 4 carry a "?" on the site, and the "passes it on" counts follow the same paths.

### Run the site

It needs Node.js 24 (pinned in `web/mise.toml`). The data it reads is committed, so nothing else has to run first:

```
cd web
npm install       # once
npm run dev       # serves http://localhost:5173
```

`npm run build` writes a static copy to `web/dist/` that any static file host can serve.

### Rebuild its data

There is no server or database: everything the site shows is computed beforehand into files under `web/public/data/` (about 190 MB). Rebuild them only after the analysis changes, from the local Parquet download, in this order:

```
python analysis/export_web.py data/raw/2026-10-12 --driver-memory 14g
python analysis/cluster_map.py
```

The first command reuses the study's Spark stages and the extended influence measures, so the site's numbers come from the same computation as `results/`; it took about 4.5 minutes on the setup above. It also stages intermediate tables in `data/web_export/`, so `--from-staging` rebuilds the JSON without Spark, for example with a different `--nodes`. The second needs networkx and scipy but not Spark and took about a minute. Rerun it whenever the graph changes, since it also writes the cluster of each graph package. Each committed rebuild adds tens of MB to the repository history, so commit new data once it has settled.

## Result dictionary

| Files | Observation and interpretation |
| --- | --- |
| inventory, profile, licenses | Full version and package counts, plus metadata for one selected highest stable release per package. License strings keep the source grouping. |
| controls, key_checks, advisory_join, volume | Release, key and join diagnostics. An annotation row has a source-qualified advisory ID before alias consolidation. |
| audit | One row per position. Resolved requires processed=true and error=false. Complete additionally requires all observed dependency-version keys to match and valid depths. |
| q1_top, q1_concentration | One directed package pair per distinct, non-self, direct relationship from a resolved latest root. The top 1% denominator includes only targets with positive indegree. |
| q2_exposure, q2_overlap | Count of complete latest roots exposed per layer. The second table gives eight mutually exclusive cells and includes roots with no dependency rows. |
| q3_reach, severity | One row per canonical advisory observed on a direct or deeper dependency, with distinct downstream package count. Maximum available CVSS v3 across aliases. |
| q4_changes, q4_profiles, q4_examples | Paired releases with complete coverage in both versions. Counts by set change, predecessor dependency-count band and three deterministic examples per class. |
| q5_candidates | Top 100 direct dependency targets. Baseline and alternate weights are in conf/study.json. Empty rank means evidence for the score was incomplete. Stars, forks and issues appear only for a unique linked repository and are contextual. |
| extended/trend_exposure, extended/trend_changes | Exposure by release position (1 = highest stable) and change classes between consecutive positions, for cohort `all` (every complete release) and `balanced` (packages whose five highest releases are all complete). |
| extended/influence_top, extended/influence_agreement, extended/pagerank_summary | Direct dependents, transitive dependents and PageRank with a rank by each, for every package in the top 100 of any measure; top-k overlaps and Spearman correlations between measures over the Q1 targets; PageRank convergence. |
| extended/review_by_measure | Q5's review score with the reliance signal taken from each measure; measure `direct` equals q5_candidates. |
| extended/exposure_by_kind, extended/changes_by_kind | Q2 exposure and Q4 change classes for all advisories, vulnerabilities only and malicious-package reports only (OSV `MAL-` IDs). |
| extended/releases_by_month, extended/advisories_by_year, extended/exposure_by_age, extended/ecosystem_summary | Versions and new packages per UTC month; canonical advisories by year of first disclosure with severity, reach and malicious-package counts; exposure of complete latest releases by publication year; totals the checks reconcile against. |
| benchmark/scaling, benchmark/environment | Spark run time, speedup and parallel efficiency by number of local cores, whether each run matched all 18 tables, and the machine the runs used. |

## Run provenance

Full US BigQuery script job `job_6ashLhF-qgnbTteyYxlHNszJjkXu`, team project, 2026-11-20. Console reported SUCCESS, 35 statements, 126 seconds. Final output job `script_job_d04217e2836932df8d651b585eb11bdd_34`. Source-only estimate 14.52 GB as displayed. Cached or temporary table reads differ from source estimates. Pilot query job `job_2ktNLlZgVWkKPoxyPRlFic6Jstd9`. Estimated scan 1.9 GB. Raw registries, project popularity and validated exposure describe the recorded snapshot; they do not measure installations or exploitation.

Sources: https://docs.deps.dev/bigquery/v1/ and https://docs.deps.dev/glossary/. Registry control URLs are retained in the Stage 1 release-history CSV.
