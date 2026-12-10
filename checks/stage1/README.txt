Stage 1 | Validate stable release selection
Vulnerability Exposure in the PyPI Dependency Network | CS-GY 6513-E

Question
Can the selection rule distinguish the highest stable version of a package from its preceding stable version? Only the highest enters the main current-state cohort. The predecessor is used for upgrade comparisons where available. A package with one stable release can still enter the current-state cohort.

Completed registry control
The frozen CSV records the version labels and displayed publication dates from the public PyPI release histories for three deliberately chosen packages. Releases with a displayed date through 2026-10-12 were eligible. In these controls, all candidate dates are years before that cutoff. The pages reflect currently visible history and may omit deleted releases. They give an independent comparison for the historical BigQuery extract.

The offline check processed 31 distinct package-version records, including 6 pre-releases and 25 stable releases. It yielded three version pairs. Toml exposes a string-sort error. Defusedxml exposes a pre-release filter error. Pytz-deprecation-shim has two releases on the same displayed day, including a post-release. The sample was chosen to detect errors and does not estimate their frequency across PyPI.

Files
pypi_release_history.csv     Frozen PyPI evidence, one row per displayed release
check_registry.py            Rebuilds the control table with Python and packaging
pypi_control_results.csv     Computed version pairs, counts and sorting diagnostics
01_check_snapshot.sql        Read-only historical BigQuery validation
snapshot_results.csv         Its three result rows from the team project

Reproduce the completed check
From this directory, run python check_registry.py with the packaging module installed. It reads the frozen CSV and rewrites pypi_control_results.csv. The input links identify the release-history pages. Python packaging.version.Version supplies PEP 440 ordering. Post-releases qualify. Pre- and development releases are excluded. Dates are calendar dates as displayed by PyPI. The text-sort column is a deliberately naive comparison.

Validate the project snapshot
Open https://console.cloud.google.com/bigquery in a project with BigQuery access. Paste the entire SQL file into a GoogleSQL query, inspect the estimated bytes, and run. The query reads only the snapshot catalog and the three named packages' version metadata from the target UTC date. Save the three result rows as CSV, including snapshot_at and check_status. The rows from the team's run are in snapshot_results.csv: the snapshot 2026-10-12 21:01:01.783976 UTC was found once, and for all three packages the highest and preceding stable versions agree with the registry control. defusedxml and pytz-deprecation-shim report MATCH. toml reports MISSING_SELECTION_FIELDS because one of its 17 inventory rows lacks a field used for selection; its selected pair, 0.10.2 and 0.10.1, is still the expected one.

MATCH means both observed versions agree with the registry control and the key, selection-field and ordinal checks passed. An unexpected pair or a missing package requires inspection before scaling up. SNAPSHOT_MISSING or MULTIPLE_SNAPSHOTS_ON_DATE means the exact timestamp must be recovered from the original query/export log. The query will not silently substitute the latest snapshot. Zero source rows in that case give no information about the package. A single stable version is valid in the main study and simply has no upgrade comparison; the three chosen controls do have predecessors.

Sources
Team revised proposal, pp. 3-5, release selection and validation.
https://docs.deps.dev/bigquery/v1/
https://packaging.python.org/en/latest/specifications/version-specifiers/
https://pypi.org/project/defusedxml/#history
https://pypi.org/project/pytz-deprecation-shim/#history
https://pypi.org/project/toml/#history
