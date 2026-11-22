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

The reported full-cohort execution used BigQuery and the successful independent replay used Python sets. The proposal's Spark implementation is supplied separately. The local environment blocked the Python-to-JVM socket, so no Spark performance or output is reported. With PySpark 4.0.1 and Java 17+ available, use `python checks/replay_spark.py` to run the archived nine-package sample and verify its four change classes.

For a full Parquet run, install google-cloud-bigquery and google-cloud-storage and authenticate to the team project. Run `python extract.py` for the snapshot lookup and estimates. Use `python extract.py --write-to gs://BUCKET/FRESH_PREFIX` to write the normalized shards into an existing compatible bucket. Run `spark-submit analysis/run_spark.py INPUT_PREFIX NEW_OUTPUT_DIRECTORY` on a configured Spark environment. For GCS input, install a compatible GCS connector or first copy the folders to local storage. The full Spark replay and GCS export were not executed for this report.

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
