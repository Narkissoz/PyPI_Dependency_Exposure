"""Presentation figures: one 16:9 slide per finding, drawn from the committed result tables.

Each figure is a full slide (13.33 x 7.5 in, so font sizes are slide points): a headline that
states the finding, a one-line subtitle, the chart, and a source line. Run from the repo root:

    python deck_figures.py            # writes figures/deck/*.png
    python deck_figures.py --svg      # also writes an SVG next to each PNG
"""
import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import FancyBboxPatch
from matplotlib.ticker import FuncFormatter, PercentFormatter

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
OUT = ROOT / "figures" / "deck"
SOURCE = "Source: deps.dev BigQuery snapshot 2026-10-12, PyPI"

# One accent hue (blue) carries the story; orange is the single contrast series; gray is context.
INK, MUTED, FAINT, GRID = "#191919", "#666666", "#9c9c9c", "#e6e6e6"
BLUE, BLUE_DARK, BLUE_LIGHT, ORANGE, ORANGE_DARK = "#257de0", "#0f4a96", "#9dc8f7", "#f47230", "#993c1d"
BLUE_RAMP = ["#84b9f3", "#519ced", "#2370cd", "#0f4a96"]  # ordinal: low -> critical

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Inter", "Helvetica Neue", "Arial", "Ubuntu Sans", "DejaVu Sans"],
    "font.size": 14,
    "text.color": INK,
    "axes.labelcolor": MUTED,
    "axes.labelsize": 14,
    "axes.edgecolor": GRID,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.spines.left": False,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.labelsize": 13,
    "ytick.labelsize": 13,
    "xtick.major.size": 0,
    "ytick.major.size": 0,
    "savefig.facecolor": "white",
})


def table(name, **read_options):
    return pd.read_csv(RESULTS / f"{name}.csv", **read_options)


def slide(headline, subtitle, note=None):
    """A blank slide with headline, subtitle and source line; returns the figure."""
    fig = plt.figure(figsize=(13.333, 7.5))
    fig.text(0.05, 0.92, headline, fontsize=26, va="top")
    fig.text(0.05, 0.835, subtitle, fontsize=16, color=MUTED, va="top")
    footer = SOURCE if note is None else f"{note}   ·   {SOURCE}"
    fig.text(0.05, 0.035, footer, fontsize=11, color=FAINT)
    return fig


def takeaway(fig, text, x=0.05, y=0.095):
    """The one sentence the audience should remember, set in the accent ink above the source line."""
    fig.text(x, y, text, fontsize=16, color=BLUE_DARK)


def legend(fig, x, y, items):
    """A row of colour swatches with labels, in figure coordinates."""
    for color, label in items:
        fig.patches.append(FancyBboxPatch((x, y), 0.011, 0.02, boxstyle="round,pad=0,rounding_size=0.003",
                                          transform=fig.transFigure, facecolor=color, linewidth=0))
        fig.text(x + 0.017, y + 0.01, label, fontsize=13, color=MUTED, va="center")
        x += 0.04 + len(label) * 0.0078


def bar_gaps(bars):
    """A white edge on every bar gives the 2px surface gap between neighbouring fills."""
    for bar in bars:
        bar.set_edgecolor("white")
        bar.set_linewidth(2)


# ---------------------------------------------------------------- 1. concentration


def concentration(save):
    q1 = table("q1_concentration").iloc[0]
    share = q1.top_edges / q1.edges
    fig = slide(f"1% of packages receive {share:.1%} of all dependency links",
                f"{q1.top_targets:,} of {q1.targets:,} depended-on packages hold "
                f"{q1.top_edges:,} of {q1.edges:,} direct links from latest releases")
    ax = fig.add_axes([0.05, 0.14, 0.44, 0.62])
    filled = round(share * 100)
    for i in range(100):
        row, col = divmod(i, 10)
        color = BLUE if i < filled else "#dfe9f5"
        ax.add_patch(FancyBboxPatch((col + 0.08, 9 - row + 0.08), 0.84, 0.84,
                                    boxstyle="round,pad=0,rounding_size=0.12", linewidth=0, facecolor=color))
    ax.set_xlim(0, 10), ax.set_ylim(0, 10), ax.set_aspect("equal"), ax.axis("off")
    fig.text(0.05, 0.095, "Each square is 1% of links", fontsize=12, color=FAINT)

    x = 0.56
    fig.text(x, 0.66, f"{share:.1%}", fontsize=64, color=BLUE_DARK)
    fig.text(x, 0.60, f"of {q1.edges / 1e6:.2f} million direct dependency links", fontsize=16, color=MUTED)
    fig.text(x, 0.565, "point at the top 1% of packages", fontsize=16, color=MUTED)
    top = table("q1_top").sort_values("degree_rank").head(5)
    fig.text(x, 0.42, "Most depended-on directly", fontsize=14, color=MUTED)
    for i, r in enumerate(top.itertuples()):
        y = 0.37 - i * 0.05
        fig.text(x, y, r.name, fontsize=16)
        fig.text(x + 0.3, y, f"{r.dependents:,}", fontsize=16, ha="right", color=MUTED)
    save(fig, "01_concentration")


# ---------------------------------------------------------------- 2. direct vs transitive


def direct_vs_transitive(save):
    top = table("extended/influence_top").sort_values("transitive_rank").head(8).reset_index(drop=True)
    fig = slide("Counted through the whole graph, idna is the most depended-on package",
                "Latest releases that depend on each package, at any depth and directly; top 8 by any depth",
                note="Any-depth counts include the direct ones")
    legend(fig, 0.2, 0.755, [(BLUE, "Any depth (transitive)"), (ORANGE, "Direct only")])
    ax = fig.add_axes([0.2, 0.1, 0.62, 0.63])
    largest = top.transitive_dependents.max()
    rows = top.index.to_numpy()
    bar_gaps(ax.barh(rows - 0.18, top.transitive_dependents, height=0.34, color=BLUE))
    bar_gaps(ax.barh(rows + 0.18, top.dependents, height=0.34, color=ORANGE))
    for i, r in top.iterrows():
        ax.text(r.transitive_dependents + largest * 0.01, i - 0.18, f"{r.transitive_dependents:,}",
                va="center", fontsize=13)
        ax.text(r.dependents + largest * 0.01, i + 0.18, f"{r.dependents:,}", va="center", fontsize=13,
                color=MUTED)
        ax.text(-largest * 0.02, i, r["name"], ha="right", va="center", fontsize=16)
        far = r.direct_rank > 20
        ax.text(1.03, i, f"#{r.direct_rank}", transform=ax.get_yaxis_transform(), va="center", fontsize=16,
                color=BLUE_DARK if far else MUTED)
    ax.text(1.03, -0.75, "Direct rank", transform=ax.get_yaxis_transform(), fontsize=13, color=FAINT)
    ax.set_ylim(len(top) - 0.45, -0.6), ax.set_xlim(0, largest * 1.12)
    ax.set_yticks([]), ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:.0f}k"))
    ax.grid(axis="x", color=GRID), ax.set_axisbelow(True)
    save(fig, "02_direct_vs_transitive")


# ---------------------------------------------------------------- 3. exposure layers


def exposure_layers(save):
    overlap = table("q2_overlap")
    total = table("q2_exposure").iloc[0]
    exposed = int(total.any_layer)

    def roots(self_hit, direct, deep):
        hit = overlap[(overlap.self_hit == self_hit) & (overlap.direct_hit == direct) & (overlap.deep_hit == deep)]
        return int(hit.roots.sum())

    own = int(overlap[overlap.self_hit == 1].roots.sum())
    parts = [("Direct dependency only", roots(0, 1, 0), BLUE),
             ("Direct and deeper", roots(0, 1, 1), BLUE_LIGHT),
             ("Deeper dependency only", roots(0, 0, 1), BLUE_DARK),
             ("Own code", own, ORANGE)]
    deep_only = parts[2][1]
    fig = slide(f"{exposed / total.denominator:.2%} of latest releases are exposed, "
                "almost all through dependencies",
                f"{exposed:,} of {int(total.denominator):,} complete latest releases have a known advisory "
                "somewhere in their dependency graph")
    ax = fig.add_axes([0.05, 0.36, 0.9, 0.22])
    left = 0
    for label, n, color in parts:
        bar_gaps(ax.barh(0, n, left=left, height=0.8, color=color))
        if label != "Own code":
            ax.text(left + n / 2, 0.62, f"{n:,}", ha="center", va="bottom", fontsize=26)
            ax.text(left + n / 2, -0.62, label, ha="center", va="top", fontsize=15, color=MUTED)
        left += n
    ax.annotate(f"Own code {own:,} ({own / exposed:.1%})", xy=(exposed - own / 2, -0.42),
                xytext=(exposed, -1.15), ha="right", va="top", fontsize=15, color=MUTED,
                arrowprops=dict(arrowstyle="-", color=ORANGE, lw=1.5, relpos=(1, 1)))
    ax.set_xlim(0, exposed), ax.set_ylim(-0.6, 0.6), ax.axis("off")
    takeaway(fig, f"Auditing direct dependencies alone would miss {deep_only:,} releases "
                  f"({deep_only / exposed:.0%} of the exposed).", y=0.15)
    save(fig, "03_exposure_layers")


# ---------------------------------------------------------------- 4. severity vs reach


def severity_reach(save):
    # keep_default_na: "None" is a CVSS band here, not a missing value
    severity = table("severity", keep_default_na=False).set_index("severity")
    bands = ["Missing", "Low", "Medium", "High", "Critical"]
    names = ["No score", "Low", "Medium", "High", "Critical"]
    fig = slide("Severe advisories spread less widely, not more",
                "Mean number of complete latest releases each advisory reaches, by CVSS severity band",
                note=f"{int(severity.loc['None', 'advisories'])} advisories scored 0.0 are not shown")
    ax = fig.add_axes([0.08, 0.24, 0.84, 0.5])
    values = severity.loc[bands, "mean_reach"].to_numpy()
    bar_gaps(ax.bar(range(5), values, width=0.6, color=["#c8c8c8"] + BLUE_RAMP))
    for i, band in enumerate(bands):
        ax.text(i, values[i] + 15, f"{values[i]:.0f}", ha="center", va="bottom", fontsize=24)
        ax.text(i, -0.05, names[i], transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=16)
        ax.text(i, -0.14, f"{int(severity.loc[band, 'advisories']):,} advisories",
                transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=13, color=MUTED)
    ax.axvline(0.5, color=GRID, lw=1.5, ls=(0, (4, 4)))
    ax.axhline(0, color=GRID, lw=1.5)
    ax.set_xticks([]), ax.set_yticks([]), ax.spines["bottom"].set_visible(False)
    ax.set_xlim(-0.6, 4.6), ax.set_ylim(0, values.max() * 1.15)
    low, critical = severity.loc["Low", "mean_reach"], severity.loc["Critical", "mean_reach"]
    fig.text(0.6, 0.66, f"Critical advisories reach {low / critical:.1f}x fewer\nreleases than low ones",
             fontsize=17, color=BLUE_DARK, linespacing=1.05)
    save(fig, "04_severity_reach")


# ---------------------------------------------------------------- 5. release trend


def release_trend(save):
    trend = table("extended/trend_exposure")
    balanced = trend[trend.cohort == "balanced"]
    fig = slide("Upgrading barely changes exposure for the same packages",
                "Share of complete releases with a known advisory, from each package's 5th newest release "
                "to its latest")
    legend(fig, 0.08, 0.755, [(BLUE, f"Same {int(balanced.roots.iloc[0]):,} packages at every position"),
                              (FAINT, "All packages (the mix changes by position)")])
    ax = fig.add_axes([0.08, 0.2, 0.8, 0.52])
    for cohort, color in [("all", FAINT), ("balanced", BLUE)]:
        rows = trend[trend.cohort == cohort].sort_values("pos", ascending=False)
        share = rows.exposed_share.to_numpy() * 100
        x = range(len(share))
        ax.plot(x, share, color=color, lw=3, solid_capstyle="round", zorder=3)
        ax.scatter(x, share, s=90, color=color, edgecolor="white", linewidth=2, zorder=4)
        ax.text(4.12, share[-1], f"{share[-1]:.2f}%", ha="left", va="center", fontsize=20)
        # The two lines start almost together: label each to the left, the higher one above.
        offset = 0.45 if cohort == "all" else -0.45
        ax.text(-0.14, share[0] + offset, f"{share[0]:.1f}%", ha="right", va="center", fontsize=15,
                color=MUTED if cohort == "all" else BLUE_DARK)
    ax.set_xticks(range(5), ["5th newest", "4th", "3rd", "2nd", "Latest"], fontsize=15, color=INK)
    ax.set_ylim(0, 15), ax.set_xlim(-0.65, 4.55)
    ax.yaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.grid(axis="y", color=GRID), ax.set_axisbelow(True)
    ax.spines["bottom"].set_visible(False)
    takeaway(fig, "The drop across all packages mostly reflects which packages have five releases, "
                  "not upgrades fixing anything.")
    save(fig, "05_release_trend")


# ---------------------------------------------------------------- 6. change direction


def change_direction(save):
    profiles = table("q4_profiles").pivot(index="previous_dependencies", columns="change_class", values="pairs")
    bands = ["0", "1-5", "6-20", "21+"]
    profiles = profiles.loc[bands].fillna(0)
    per_thousand = profiles.div(profiles.sum(axis=1), axis=0) * 1000
    unchanged = profiles.unchanged / profiles.sum(axis=1)
    changes = table("q4_changes").set_index("change_class").pairs
    fig = slide(f"{changes.unchanged / changes.sum():.1%} of upgrades leave exposure unchanged",
                "Release pairs per 1,000 whose newer release drops or adds advisories, "
                "by dependency count of the older release")
    ax = fig.add_axes([0.26, 0.18, 0.52, 0.56])
    largest = per_thousand[["reduced", "introduced"]].max().max()
    reduced, introduced = per_thousand.reduced, per_thousand.introduced
    rows = range(len(bands))
    bar_gaps(ax.barh(rows, -reduced, height=0.56, color=BLUE))
    bar_gaps(ax.barh(rows, introduced, height=0.56, color=ORANGE))
    for i, band in enumerate(bands):
        ax.text(-reduced[band] - 0.6, i, f"{reduced[band]:.1f}", ha="right", va="center", fontsize=15)
        ax.text(introduced[band] + 0.6, i, f"{introduced[band]:.1f}", ha="left", va="center", fontsize=15)
        name = "No dependencies" if band == "0" else f"{band} dependencies"
        ax.text(-largest * 1.4, i, name, ha="right", va="center", fontsize=16)
        ax.text(largest * 1.25, i, f"{unchanged[band]:.1%}", ha="left", va="center", fontsize=16, color=MUTED)
    ax.axvline(0, color=INK, lw=1)
    ax.text(-1, -0.7, "Advisories removed", ha="right", fontsize=14, color=BLUE_DARK)
    ax.text(1, -0.7, "Advisories added", ha="left", fontsize=14, color=ORANGE_DARK)
    ax.text(largest * 1.25, -0.7, "Unchanged", ha="left", fontsize=14, color=MUTED)
    ax.set_xlim(-largest * 1.2, largest * 1.2), ax.set_ylim(len(bands) - 0.4, -0.9), ax.axis("off")
    takeaway(fig, "With 6 or more dependencies, removals are about twice as common as additions.")
    save(fig, "06_change_direction")


# ---------------------------------------------------------------- 7. ecosystem growth


def ecosystem_growth(save):
    months = table("extended/releases_by_month")
    yearly = months.groupby(months.month.str[:4].astype(int)).versions.sum().loc[2012:]
    age = table("extended/exposure_by_age").dropna(subset=["release_year"]).astype({"release_year": int})
    age = age[age.release_year >= 2012].set_index("release_year")
    fig = slide("PyPI publishing keeps accelerating, and newer packages depend on more",
                "Versions published per year (left); complete latest releases by the year they came out (right)",
                note="2026 runs to the snapshot on October 12")
    ticks = [2012, 2016, 2020, 2024, 2026]

    left = fig.add_axes([0.06, 0.14, 0.4, 0.56])
    colors = [BLUE] * (len(yearly) - 1) + [BLUE_LIGHT]
    bar_gaps(left.bar(yearly.index, yearly.values / 1e6, color=colors, width=0.8))
    for year in [2016, 2021, 2026]:
        # The label is wider than a bar, so it clears the next (taller) bar as well.
        top = yearly.loc[year:year + 1].max()
        left.text(year, top / 1e6 + 0.05, f"{yearly[year] / 1e6:.2f}M", ha="center", fontsize=14)
    left.set_title("Versions published (millions)", loc="left", fontsize=15, color=MUTED, pad=14)
    left.set_xticks(ticks), left.grid(axis="y", color=GRID), left.set_axisbelow(True)

    right = fig.add_axes([0.56, 0.14, 0.38, 0.56])
    right.plot(age.index, age.mean_dependencies, color=BLUE, lw=3, marker="o", markersize=9,
               markeredgecolor="white", markeredgewidth=2)
    for year in [2016, 2020, 2026]:
        right.text(year, age.mean_dependencies[year] + 1.3, f"{age.mean_dependencies[year]:.1f}", ha="center",
                   fontsize=14)
    right.set_title("Mean resolved dependencies of a latest release", loc="left", fontsize=15, color=MUTED, pad=14)
    right.set_xticks(ticks), right.set_ylim(0, 26), right.grid(axis="y", color=GRID), right.set_axisbelow(True)
    save(fig, "07_ecosystem_growth")


# ---------------------------------------------------------------- 8. review sensitivity


def review_sensitivity(save):
    review = table("extended/review_by_measure").dropna(subset=["review_rank"])
    review = review[review.review_rank <= 10]
    columns = [("direct", "Direct dependents"), ("pagerank", "PageRank"), ("transitive", "Any-depth dependents")]
    ranks = {m: review[review.measure == m].set_index("name").review_rank.astype(int) for m, _ in columns}
    fig = slide("Which packages to review first depends on how influence is measured",
                "Top 10 of the review score under each influence measure; lines join the same package")
    legend(fig, 0.06, 0.755, [(BLUE, "In two or more top 10s"), (ORANGE, "In only one")])
    ax = fig.add_axes([0.06, 0.08, 0.88, 0.64])
    xs = [0.0, 1.0, 2.0]
    for (m_a, _), (m_b, _), x_a, x_b in zip(columns, columns[1:], xs, xs[1:]):
        for name in ranks[m_a].index.intersection(ranks[m_b].index):
            ax.plot([x_a, x_b], [ranks[m_a][name], ranks[m_b][name]], color=BLUE_LIGHT, lw=2.5,
                    solid_capstyle="round", zorder=1)
    for (measure, title), x in zip(columns, xs):
        ax.text(x, -0.15, title, ha="center", fontsize=16, color=MUTED)
        for name, rank in ranks[measure].items():
            alone = all(name not in ranks[m] for m, _ in columns if m != measure)
            color = ORANGE if alone else BLUE
            label = f"{rank}. {name}"
            if x == 1.0:  # middle column: label sits on the line, masked by a white box
                ax.text(x, rank, label, ha="center", va="center", fontsize=15, zorder=3,
                        bbox=dict(facecolor="white", edgecolor=color, boxstyle="round,pad=0.15", lw=1.2))
                continue
            ax.scatter(x, rank, s=80, color=color, zorder=3, edgecolor="white", linewidth=1.5)
            ax.text(x - 0.04 if x == 0 else x + 0.04, rank, label, ha="right" if x == 0 else "left",
                    va="center", fontsize=15)
    ax.set_xlim(-0.45, 2.45), ax.set_ylim(10.5, -0.6), ax.axis("off")
    save(fig, "08_review_sensitivity")


# ---------------------------------------------------------------- 9. scaling


def scaling(save):
    bench = table("benchmark/scaling").set_index("cores")
    base, fastest = bench.spark_seconds[1], bench.iloc[-1]
    cores = bench.index.to_numpy()
    fig = slide(f"Spark recomputes the whole study in {fastest.spark_seconds:.0f} s on "
                f"{cores[-1]} cores, {base / fastest.spark_seconds:.1f}x faster than one",
                "Local-mode run time for all 18 study tables by core count; every run matched BigQuery exactly")
    ax = fig.add_axes([0.08, 0.16, 0.62, 0.58])
    ideal = base / cores
    ax.plot(cores, ideal, color=FAINT, lw=1.8, ls=(0, (5, 4)), zorder=2)
    ax.text(12, base / 12 * 0.68, "Perfect scaling", fontsize=13, color=FAINT, ha="center")
    ax.plot(cores, bench.spark_seconds, color=BLUE, lw=3, marker="o", markersize=10,
            markeredgecolor="white", markeredgewidth=2, zorder=3)
    for c, seconds in bench.spark_seconds.items():
        ax.text(c, seconds * 1.13, f"{seconds:.0f} s", ha="center", fontsize=14)
    ax.set_xscale("log", base=2), ax.set_yscale("log")
    ax.set_xticks(cores, [str(c) for c in cores]), ax.set_xlabel("Cores (local[N])")
    ax.set_yticks([15, 30, 60, 120, 240, 480], ["15 s", "30 s", "60 s", "2 min", "4 min", "8 min"])
    ax.minorticks_off(), ax.set_ylim(10, 600), ax.grid(color=GRID), ax.set_axisbelow(True)

    stats = [(f"{base / bench.spark_seconds[8]:.1f}x", "faster at 8 cores"),
             (f"{base / fastest.spark_seconds:.1f}x", f"faster at {cores[-1]} cores"),
             ("18 / 18", "tables match BigQuery")]
    for i, (value, label) in enumerate(stats):
        y = 0.62 - i * 0.17
        fig.text(0.76, y, value, fontsize=34, color=BLUE_DARK)
        fig.text(0.76, y - 0.045, label, fontsize=15, color=MUTED)
    save(fig, "09_scaling")


FIGURES = [concentration, direct_vs_transitive, exposure_layers, severity_reach, release_trend,
           change_direction, ecosystem_growth, review_sensitivity, scaling]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--svg", action="store_true", help="also write SVG files")
    parser.add_argument("--dpi", type=int, default=150, help="PNG resolution (150 gives 2000 x 1125)")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    def save(fig, name):
        fig.savefig(OUT / f"{name}.png", dpi=args.dpi)
        if args.svg:
            fig.savefig(OUT / f"{name}.svg")
        plt.close(fig)
        print(f"wrote figures/deck/{name}.png")

    for draw in FIGURES:
        draw(save)


if __name__ == "__main__":
    main()
