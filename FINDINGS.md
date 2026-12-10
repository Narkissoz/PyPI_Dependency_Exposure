# Findings so far

Plain summary of what the study and the extended analyses found, for teammates writing the report and slides. Every number comes from the deps.dev snapshot of 2026-10-12 (PyPI only) and can be traced to a CSV under `results/` (study), `results/extended/` (extended analyses) or `results/benchmark/` (scaling). How to rerun everything is in the README.

## Data in one paragraph

9,952,968 PyPI versions; 41,106,533 resolved dependency rows for the five newest stable releases of each package; 25,637 advisory records merged into 18,601 distinct advisories by following their aliases. A release is used only if deps.dev resolved it without error and every dependency row matches a real version ("complete"). The study compares each package's latest and previous stable release; the extended analyses use all five.

## Q1. Which packages does PyPI depend on most?

Method: one latest release per package; count distinct packages that depend on it directly (depth 1, no self-dependency). This gives 2,282,894 direct links to 91,950 packages.

- Dependence is highly concentrated: the top 1% of depended-on packages (920) receive 1,814,231 links, **79.5%** of all.
- Top five by direct dependents: numpy 107,499, requests 89,037, pandas 63,774, pydantic 59,471, pyyaml 48,430 (then httpx, scipy, matplotlib, click, rich).
- Counting **transitive** dependents (latest releases that reach a package at any depth) changes the top of the list: idna 252,081, typing-extensions 238,984, certifi 223,827, urllib3 187,436, charset-normalizer 175,579. Their direct-dependent ranks are only 71, 21, 52, 28 and 104; they are mostly pulled in through libraries such as requests and pydantic.
- **PageRank** on the same direct graph (damping 0.85, converged in 78 iterations) ranks numpy, requests and typing-extensions first.
- The three measures agree overall (Spearman 0.89 direct vs transitive, 0.70 direct vs PageRank over the 91,950 packages) but not at the top: the top 10 by direct and by transitive dependents share only 2 packages; direct and PageRank share 7.

Takeaway: a few hundred packages carry most of PyPI, and counting only direct dependents understates low-level infrastructure packages.

## Q2. How many releases carry a known advisory, and through which layer?

Method: 825,230 complete latest releases. A release is exposed if the release itself, a direct dependency or a deeper dependency (the exact resolved version) carries a known advisory.

- **80,442 (9.75%)** are exposed.
- By layer (a release can hit several): the release itself 275 (0.03%), a direct dependency 56,242 (6.82%), a deeper dependency 41,483 (5.03%).
- Mutually exclusive cells: direct only 38,714; deep only **23,980**; direct and deep 17,473; self only 211; the remaining combinations are small.
- Almost all exposure comes from dependencies, and about 30% of exposed releases (the 23,980) would be missed by checking direct dependencies only.
- Malicious-package reports (OSV `MAL-` IDs) make up 11,797 of the 18,601 advisories but expose only 18 latest releases, 16 of them through nothing else. Excluding them leaves Q2 essentially unchanged (80,426 exposed). A likely reason is that malicious packages are removed from PyPI and so rarely appear as resolved dependencies.

## Q3. Do the most severe advisories spread the widest?

Method: an advisory's reach is the number of latest releases that hit it through a direct or deeper dependency; severity is the highest CVSS v3 score among its aliases.

- No. The widest-reaching advisories are 13 unscored `OSV-2021-*` entries, each reaching exactly 9,853 releases (most likely the same widely used package version). The widest scored one is CVE-2026-25645 (CVSS 5.5, 9,091 releases).
- Across 3,153 scored advisories, CVSS and reach have a Spearman correlation of **−0.154**.
- Mean reach falls as severity rises: unscored 745, Low 319, Medium 302, High 294, Critical 134 releases.

Takeaway: prioritising by CVSS alone overlooks medium or unscored advisories that sit under many packages. One possible explanation (not tested) is that severe issues get fixed and upgraded faster.

## Q4. Does a new release change its known exposure?

Method: 574,085 pairs of a latest release and the release before it, both complete. The advisory sets are compared and each pair is classed as unchanged, reduced, introduced or mixed.

| Class | Pairs | Share |
| --- | --- | --- |
| Unchanged | 559,487 | 97.46% |
| Reduced | 7,629 | 1.33% |
| Introduced | 5,706 | 0.99% |
| Mixed | 1,263 | 0.22% |

- Releases with more dependencies change more often. The unchanged share is 99.09% when the previous release had no dependencies, 98.35% for 1–5, 97.09% for 6–20 and 94.66% for more than 20.
- Packages whose previous release had no dependencies almost only *introduce* advisories (1,842 introduced vs 49 reduced), because they add dependencies. Packages that already had dependencies reduce about twice as often as they introduce.

Extended, over five releases:

- Every step (2→1, 3→2, 4→3, 5→4) changes the advisories of only 2.4% to 2.8% of pairs, and every step reduces more often than it introduces.
- Exposed share by release position:

  | Position | 5th newest | 4th | 3rd | Previous | Latest |
  | --- | --- | --- | --- | --- | --- |
  | All complete releases | 13.08% | 12.58% | 11.93% | 11.16% | 9.75% |
  | Same 319,629 packages at every position | 12.97% | 13.03% | 12.96% | 12.81% | 12.45% |

  The first row suggests newer releases are much safer, but it compares different packages: only active packages with many dependencies have five releases. On the same packages the decline is small. Advisories on the release's own code do fall clearly, from 591 to 195 releases.

Takeaway: most upgrades do not change known exposure; when they do, reductions outnumber introductions, but the overall effect is small. Advisories usually describe ranges of older versions, so this measures *known* exposure, not proof that upgrading is safer.

## Q5. Which widely used packages deserve review first?

Method: the 100 packages with the most direct dependents. Score = 0.5 × reliance (direct dependents scaled by the maximum) + 0.25 × exposed + 0.15 × highest CVSS / 10 + 0.1 × deprecated. Alternate weights 0.35 / 0.35 / 0.2 / 0.1. Four candidates have incomplete evidence and get no score.

- Base ranking: numpy, requests, **nltk**, pandas, pydantic, pyyaml, httpx, scipy, matplotlib, click.
- nltk ranks only 88th by dependents but its latest release carries a CVSS 7.0 advisory; with the alternate weights it moves to first.
- Only nltk and tensorflow among the 100 candidates have an advisory on their latest release, so the rest of the order is driven by reliance.
- Using transitive dependents as the reliance signal gives idna, typing-extensions, certifi, urllib3, charset-normalizer, requests, numpy, six, python-dateutil, packaging (2 of the original top 10). Using PageRank keeps 7 of the original top 10. None of the 100 candidates chosen by either measure has an advisory on its latest release.

Takeaway: a high score means "worth a look", not "insecure", and the list depends strongly on how reliance is measured.

## Ecosystem

- Publishing is accelerating: 2,085,999 versions and 196,470 new packages in 2026 up to the snapshot, against 1,439,790 and 122,172 in all of 2025.
- Exposure of latest releases depends on when they were published: near 0 before 2018 (few dependencies), highest for 2023 (13.8%) and 2024 (14.2%), lower for 2026 (8.9%), probably because advisories for newer dependencies are not out yet.
- 2023 has 7,020 advisories, 6,467 of them malicious-package reports; yearly advisory trends should count those separately.

## Validation and performance

- BigQuery, the Spark DataFrame engine and the Spark SQL engine produce identical values in all 18 study tables (`checks/compare_results.py`).
- The extended tables reproduce Q1, Q2, Q4 and Q5 where they overlap, PageRank converges and sums to 1, and the ecosystem tables add up (`checks/check_extended.py`, 23 of 23 checks).
- 25 unit tests pass on a synthetic snapshot, including PageRank against a plain-Python reference.
- Run times: BigQuery 126 s; Spark study about 70 s on 32 cores; extended analyses 193 s.
- Scaling of the Spark study (one run each): 386 s on 1 core, 219 s on 2, 133 s on 4, 86 s on 8, 69 s on 16, 66 s on 32. That is 4.5 times faster on 8 cores and 5.9 times on 32; it levels off beyond 16 cores (not profiled).

## Limits

- One snapshot: an old release can look exposed only because an advisory was published later.
- deps.dev resolves each release on its own; a real environment can install other versions.
- No weighting by downloads or installs: every package counts once.
- Known advisories only, many without CVSS scores; nothing here says whether a vulnerability is reachable or exploitable.
