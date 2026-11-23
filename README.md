# Vulnerability Exposure in the PyPI Dependency Network

CS-GY 6513-E Big Data, Fall 2026. Guoqing Yu, Huiping Zhou and Haohan Liang.

## Read or present

Open `report/Final_Report.pdf` for the research paper and `report/Presentation.pdf` for the widescreen presentation. Each CSV under `results/` is an observed result from the team project. The report describes the snapshot cohort and limitations.

## Reproduce the delivered findings

1. In BigQuery Studio select project `pypi-dep-exposure-6513`, US data location, GoogleSQL. `sql/full_study.sql` is the exact analysis script. The UTC snapshot is 2026-10-12 21:01:01.783976. The script verifies this timestamp, builds temporary tables and returns one row of serialized records per result table. Inspect the source-query estimates and set maximum bytes billed before executing. The recorded run used a 50,000,000,000-byte cap. Multi-statement estimates do not cover subsequent temporary tables reliably.
2. The archived download is `results/bigquery_export.csv`. Run `python analysis/unpack.py` to recover the individual tables. This step and the validation below work offline with Python 3.10+.
3. Run `python checks/check_results.py`. It independently selects stable releases for nine cases, joins exact dependency versions, merges advisory aliases and verifies added and removed sets against the full study. It also reconciles overlap cells, paired comparisons and the severity table. `checks/pilot.sql` and `checks/pilot_export.csv` are the actual query and frozen source. `checks/stage1/` includes the independent registry records and their three BigQuery results.
4. Run `python figures.py` with pandas, numpy and matplotlib, or use `Analysis.ipynb` from the project root. The four charts are also supplied as PNG files.
5. `python build_bigquery.py` rebuilds the analysis script from its query fragments, ordered views and scoring configuration. Update both the verified timestamp and snapshot check when intentionally adapting the study to another date.

## Spark and Parquet path

The reported full-cohort execution used BigQuery and the successful independent replay used Python sets. The report includes no Spark performance or output, because the original environment blocked the Python-to-JVM socket. The full-cohort Spark run below was added later. `python checks/replay_spark.py` runs the archived nine-package sample on Spark and verifies its four change classes. After the report, it reproduced `checks/pilot_pairs.csv` with PySpark 4.3.0 on Java 21.

### Download the inputs as local Parquet

1. In a Python 3.10+ environment managed however you prefer, run `pip install -r requirements.txt`. Spark also needs a Java 17+ JDK with `JAVA_HOME` set.
2. Authenticate with an account that can run BigQuery jobs in the team project: install the Google Cloud CLI and run `gcloud auth application-default login`.
3. `python extract.py` looks up the snapshot and prints dry-run estimates for the five queries without downloading anything.
4. `python extract.py --out data/raw` runs the same five queries as the full study (`sql/versions.sql`, `annotations`, `dependencies`, `advisories`, `repos`) and streams each result through the BigQuery Storage Read API into `data/raw/2026-10-12/<table>/part-NNNNN.parquet`. `manifest.json` in that folder records rows, file checksums, job IDs and bytes billed per table. If a run stops, rerun the same command: finished tables are skipped and the interrupted one starts over. `--tables dependencies repos` downloads a subset. The dependencies table keeps the five highest stable releases per package (`download_releases` in `conf/study.json`, override with `--releases N`), while the full study used the highest two (`study_releases`), so later analyses can compare more release pairs. The five-release download is about 1 GB, with 41,106,533 dependency rows.
5. `python checks/verify_download.py data/raw/2026-10-12` checks the files against the manifest. Row counts for versions, annotations, advisories and repos must equal `results/volume.csv` from the full study. The dependencies count is compared with `results/volume.csv` for a two-release download and with `checks/expected_counts.json` for five, so every teammate's copy is identical.

`data/` is ignored by git. Run the offline tests with `python -m unittest discover -s tests`. They cover the download and verification code and, given PySpark and a JDK, both Spark engines.

### Spark

`analysis/run_spark.py` runs the full study on the downloaded tables. It writes one CSV per result table into a new folder, with the same names and columns as `results/`, plus `runtime.json` with the time spent per table. `checks/compare_results.py` then compares every table with the BigQuery results:

```
python analysis/run_spark.py data/raw/2026-10-12 data/spark/dataframe --driver-memory 16g
python checks/compare_results.py data/spark/dataframe
```

`--engine` selects the implementation. `dataframe` (the default) runs `analysis/pipeline.py`, which is written with the DataFrame API. `sql` runs the Spark SQL in `analysis/views.json` and `analysis/outputs.json`; `build_bigquery.py` compiles the same SQL into `sql/full_study.sql`. Both engines read only the dependencies of the two releases the study compares, even from a five-release download. `--driver-memory` applies when the script is started with `python`; with `spark-submit`, pass the option to `spark-submit` itself.

Local mode needs only the pip package and a JDK. If Spark warns that the hostname resolves to a loopback address, as it does on WSL, set `SPARK_LOCAL_IP=127.0.0.1`. `python extract.py --write-to gs://BUCKET/FRESH_PREFIX` can still export the inputs into a bucket instead, for example for Dataproc.

On 2026-11-22 both engines reproduced all 18 tables of `results/`, using Spark 4.3.0 in local mode with 32 cores and a 16 GB driver. The DataFrame engine took 100 seconds and the SQL engine 82 seconds; each figure is a single run.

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

## Run provenance

Full US BigQuery script job `job_6ashLhF-qgnbTteyYxlHNszJjkXu`, team project, 2026-11-20. Console reported SUCCESS, 35 statements, 126 seconds. Final output job `script_job_d04217e2836932df8d651b585eb11bdd_34`. Source-only estimate 14.52 GB as displayed. Cached or temporary table reads differ from source estimates. Pilot query job `job_2ktNLlZgVWkKPoxyPRlFic6Jstd9`. Estimated scan 1.9 GB. Raw registries, project popularity and validated exposure describe the recorded snapshot; they do not measure installations or exploitation.

Sources: https://docs.deps.dev/bigquery/v1/ and https://docs.deps.dev/glossary/. Registry control URLs are retained in the Stage 1 release-history CSV.
