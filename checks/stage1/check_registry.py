"""Reproduce the registry checks with Python 3 and the packaging module."""
import csv
from datetime import date
from itertools import groupby
from pathlib import Path

from packaging.version import Version

ROOT = Path(__file__).resolve().parent
CUTOFF = date(2026, 10, 12)
FIELDS = (
    "package", "registry_versions", "prerelease_versions", "stable_versions",
    "highest_stable", "preceding_stable", "text_sort_highest_stable",
    "latest_day", "versions_on_latest_day",
)


def compute_controls(rows):
    results = []
    eligible = [r for r in rows if date.fromisoformat(r["pypi_release_date"]) <= CUTOFF]
    eligible.sort(key=lambda r: r["package"])
    for name, group in groupby(eligible, key=lambda r: r["package"]):
        releases = list(group)
        versions = [r["version"] for r in releases]
        if len(versions) != len(set(versions)):
            raise ValueError(f"Duplicate version for {name}")
        stable = sorted((v for v in versions if not Version(v).is_prerelease),
                        key=Version, reverse=True)
        latest_day = max(r["pypi_release_date"] for r in releases)
        results.append({
            "package": name,
            "registry_versions": len(versions),
            "prerelease_versions": len(versions) - len(stable),
            "stable_versions": len(stable),
            "highest_stable": stable[0] if stable else "",
            "preceding_stable": stable[1] if len(stable) > 1 else "",
            "text_sort_highest_stable": max(stable, default=""),
            "latest_day": latest_day,
            "versions_on_latest_day": sum(r["pypi_release_date"] == latest_day for r in releases),
        })
    return results


if __name__ == "__main__":
    with (ROOT / "pypi_release_history.csv").open(encoding="utf-8", newline="") as handle:
        results = compute_controls(csv.DictReader(handle))
    with (ROOT / "pypi_control_results.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(results)
    for row in results:
        print(row["package"], row["highest_stable"], row["preceding_stable"])
