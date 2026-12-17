"""Figures which compare the two simulators over the checks.

`render_scatter` draws the wall time of libopencor against the wall time of
sbmlsim-core, one point per model and one color and marker per check, so a
point below the diagonal is a model libopencor is faster for; it draws one
of the three phases, the setup of the simulator, the integration or the two
together. `render_medians` draws the median of all three phases per check.
Every figure is written twice, for light and for dark backgrounds, and is
transparent, as the figures of the reports
(`sbml2cellml.testsuite.figure`).
"""

from math import ceil, floor, log10
from pathlib import Path
from statistics import median

from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator, StrMethodFormatter

from sbml2cellml.overview.checks import Run
from sbml2cellml.testsuite.figure import (
    DARK,
    LIGHT,
    duration_text,
    label_versions,
    setup_pairs,
    timing_pairs,
    total_pairs,
    write_variants,
)
from sbml2cellml.testsuite.results import CONVERSIONS

#: marker of the series of a check, next to its color: the figures stay
#: readable for a color vision deficiency and in print
MARKERS = ("o", "^", "s")
#: the two simulators, with the index of their color in `Theme.fills` and
#: the index of their time in a pair of `timing_pairs`
SIMULATORS = (("libopencor", 0, 1), ("sbmlsim-core", 1, 0))
#: the phases of a simulation the figures compare, in the order of the
#: panels of `render_medians`: the function which gives the seconds of the
#: two simulators per model, and the start of the title of the scatter
PHASES = {
    "setup": (setup_pairs, "Setup time"),
    "integration": (timing_pairs, "Integration time"),
    "total": (total_pairs, "Total time"),
}


def _common_versions(runs: list[Run]) -> dict[str, str]:
    """Only label versions shared by all runs in a figure."""
    if not runs:
        return {}
    shared = runs[0].result.environment().items()
    return dict(
        set(shared).intersection(
            *(run.result.environment().items() for run in runs[1:])
        )
    )


def render_scatter(
    runs: list[Run], phase: str = "integration", dark: bool = False
) -> Figure:
    """Render the wall times of the two simulators, one point per model.

    Only the models whose converted model reproduces the expected results
    are shown (`sbml2cellml.testsuite.figure.timing_pairs`): the two
    simulators integrate the same dynamics there.

    Args:
        runs: the runs of the checks.
        phase: the phase of a simulation to compare, a key of `PHASES`:
            `setup`, `integration` or `total`, the two together.
        dark: whether the figure is for a dark background.

    Returns:
        The figure with a transparent background.
    """
    theme = DARK if dark else LIGHT
    seconds, heading = PHASES[phase]
    pairs = {run.check.name: seconds(run.result) for run in runs}
    values = [
        value for check in pairs.values() for pair in check.values() for value in pair
    ]
    low = min(values) / 1.6 if values else 1e-3
    high = max(values) * 1.6 if values else 1.0

    # square axes, so the diagonal is the line of equal time
    fig = Figure(figsize=(6.2, 6.2), layout="constrained")
    fig.patch.set_alpha(0.0)
    ax = fig.add_subplot()
    ax.patch.set_alpha(0.0)
    ax.plot(
        [low, high],
        [low, high],
        color=theme.grid,
        linewidth=1.0,
        linestyle="--",
        zorder=0,
    )
    for index, run in enumerate(runs):
        fill = theme.series[index % len(theme.series)]
        marker = MARKERS[index % len(MARKERS)]
        points = pairs[run.check.name]
        ax.scatter(
            [pair[0] for pair in points.values()],
            [pair[1] for pair in points.values()],
            s=14,
            color=fill,
            marker=marker,
            alpha=0.6,
            linewidths=0,
            label=f"{run.check.short} ({len(points)})",
        )

    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(low, high)
    ax.set_ylim(low, high)
    ax.set_aspect("equal")
    ax.set_xlabel(
        "sbmlsim-core, SBML model (s)", color=theme.text_secondary, fontsize=10
    )
    ax.set_ylabel(
        "libopencor, CellML model (s)", color=theme.text_secondary, fontsize=10
    )
    faster = sum(
        1
        for check in pairs.values()
        for sbmlsim, libopencor in check.values()
        if libopencor <= sbmlsim
    )
    total = sum(len(check) for check in pairs.values())
    ax.set_title(
        f"{heading}: libopencor faster for {faster} of {total}",
        loc="left",
        color=theme.text,
        fontsize=12,
        fontweight="bold",
        pad=28,
    )
    ax.tick_params(
        axis="both", color=theme.grid, labelcolor=theme.text_secondary, labelsize=10
    )
    ax.grid(visible=True, color=theme.grid, linewidth=0.6, which="major")
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.grid)
    ax.legend(
        loc="lower left",
        bbox_to_anchor=(0.0, 1.0),
        ncols=len(runs) or 1,
        frameon=False,
        fontsize=10,
        labelcolor=theme.text_secondary,
        handlelength=1.0,
        borderaxespad=0.2,
        scatterpoints=1,
    )
    label_versions(fig, theme, _common_versions(runs))
    return fig


def render_medians(runs: list[Run], dark: bool = False) -> Figure:
    """Render the median wall time of the two simulators per phase.

    One panel per phase of `PHASES`, in every one of them one pair of bars
    per check, over the models both simulators ran
    (`sbml2cellml.testsuite.figure.timing_pairs`).

    Args:
        runs: the runs of the checks.
        dark: whether the figure is for a dark background.

    Returns:
        The figure with a transparent background.
    """
    theme = DARK if dark else LIGHT
    phases = tuple(
        (phase, [seconds(run.result) for run in runs])
        for phase, (seconds, _) in PHASES.items()
    )
    values = [
        median([pair[index] for pair in check.values()])
        for _, checks in phases
        for check in checks
        if check
        for _, _, index in SIMULATORS
    ]
    low = min(values) / 2.0 if values else 1e-3
    # room for the value at the end of a bar
    high = max(values) * 6.0 if values else 1.0

    fig = Figure(figsize=(11.4, 0.9 * (len(runs) or 1) + 1.9), layout="constrained")
    fig.patch.set_alpha(0.0)
    axes = fig.subplots(1, len(phases), sharey=True)
    for ax, (phase, checks) in zip(axes, phases, strict=True):
        ax.patch.set_alpha(0.0)
        for offset, (simulator, color, index) in zip(
            (-0.19, 0.19), SIMULATORS, strict=True
        ):
            for row, pairs in enumerate(checks):
                if not pairs:
                    continue
                value = median([pair[index] for pair in pairs.values()])
                ax.barh(
                    row + offset,
                    value,
                    height=0.34,
                    color=theme.fills[color],
                    linewidth=0,
                    label=simulator if row == 0 else None,
                )
                ax.text(
                    value * 1.25,
                    row + offset,
                    duration_text(value),
                    ha="left",
                    va="center",
                    color=theme.text_secondary,
                    fontsize=9,
                )
        ax.set_xscale("log")
        ax.set_xlim(low, high)
        ax.set_yticks(
            range(len(runs)), labels=[run.check.short for run in runs], fontsize=10
        )
        ax.set_xlabel(f"median {phase} (s)", color=theme.text_secondary, fontsize=10)
        ax.tick_params(axis="y", length=0, labelcolor=theme.text)
        ax.tick_params(
            axis="x", color=theme.grid, labelcolor=theme.text_secondary, labelsize=10
        )
        ax.xaxis.grid(visible=True, color=theme.grid, linewidth=0.6)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(theme.grid)

    # the axes share the y axis, so one inversion puts the first check on top
    axes[0].invert_yaxis()
    axes[0].set_title(
        "Median wall time of the two simulators per check",
        loc="left",
        color=theme.text,
        fontsize=12,
        fontweight="bold",
        pad=28,
    )
    axes[0].legend(
        loc="lower left",
        bbox_to_anchor=(0.0, 1.0),
        ncols=len(SIMULATORS),
        frameon=False,
        fontsize=10,
        labelcolor=theme.text_secondary,
        handlelength=1.0,
        handleheight=1.0,
        columnspacing=1.4,
        borderaxespad=0.2,
    )
    label_versions(fig, theme, _common_versions(runs))
    return fig


def write_scatter_figures(
    runs: list[Run], path: Path, phase: str = "integration"
) -> None:
    """Write the scatter of a phase for light and for dark backgrounds.

    Args:
        runs: the runs of the checks.
        path: SVG file of the figure for light backgrounds, overwritten; the
            figure for dark backgrounds goes next to it
            (`sbml2cellml.testsuite.figure.dark_path`).
        phase: the phase of a simulation, a key of `PHASES`.
    """
    write_variants(render_scatter, path, runs=runs, phase=phase)


def write_median_figures(runs: list[Run], path: Path) -> None:
    """Write the median wall times for light and for dark backgrounds.

    Args:
        runs: the runs of the checks.
        path: SVG file of the figure for light backgrounds, overwritten; the
            figure for dark backgrounds goes next to it
            (`sbml2cellml.testsuite.figure.dark_path`).
    """
    write_variants(render_medians, path, runs=runs)


def render_conversions(runs: list[Run], dark: bool = False) -> Figure:
    """Plot successful conversions on common logarithmic time bins."""
    theme = DARK if dark else LIGHT
    rows = [
        (
            run.check.short,
            [run.result.conversion_seconds(stage) for stage in CONVERSIONS],
        )
        for run in runs
    ]
    values = [t * 1000 for _, row in rows for times in row for t in times]
    # Eight bins per decade, common to every check and both directions.
    low = floor(log10(min(values))) if values else -1
    high = max(low + 1, ceil(log10(max(values)))) if values else 1
    edges = [10 ** (i / 8) for i in range(low * 8, high * 8 + 1)]
    fig = Figure(figsize=(10.5, 2.0 * len(rows) + 0.8), layout="constrained")
    fig.patch.set_alpha(0)
    axes = fig.subplots(len(rows), 2, sharex=True, squeeze=False)
    for i, (name, row) in enumerate(rows):
        for j, (direction, times) in enumerate(
            zip(CONVERSIONS.values(), row, strict=True)
        ):
            ax = axes[i, j]
            ax.patch.set_alpha(0)
            ax.set_xscale("log")
            ax.set_xlim(edges[0], edges[-1])
            ax.set_xticks(
                [10**k for k in range(low, high + 1)],
                labels=[f"{10**k:g}" for k in range(low, high + 1)],
            )
            ax.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
            ax.grid(axis="y", color=theme.grid, linewidth=0.6)
            ax.set_axisbelow(True)
            ax.tick_params(
                which="both", color=theme.grid, labelcolor=theme.text_secondary
            )
            ax.spines[["top", "left", "right"]].set_visible(False)
            ax.spines["bottom"].set_color(theme.grid)
            ax.set_title(
                f"{name} · {len(times):,}", loc="left", fontsize=10, color=theme.text
            )
            if times:
                ax.hist(
                    [t * 1000 for t in times],
                    bins=edges,
                    rwidth=0.92,
                    color=theme.series[j],
                )
                center = median(times)
                ax.axvline(
                    center * 1000, color=theme.text, linestyle="--", linewidth=1.3
                )
                ax.set_title(
                    f"Median {duration_text(center)}",
                    loc="right",
                    fontsize=10,
                    color=theme.text_secondary,
                )
            if i == 0:
                ax.text(
                    0.5,
                    1.26,
                    direction,
                    transform=ax.transAxes,
                    ha="center",
                    va="bottom",
                    color=theme.text,
                    fontsize=13,
                    fontweight="bold",
                )
            if i == len(rows) - 1:
                ax.set_xlabel("Conversion time (ms)", color=theme.text_secondary)
    fig.supylabel("Models per bin", color=theme.text_secondary, fontsize=11)
    label_versions(fig, theme, _common_versions(runs))
    return fig


def render_conversion_boxes(runs: list[Run], dark: bool = False) -> Figure:
    """Compare conversion times on the same log scale in both directions."""
    theme = DARK if dark else LIGHT
    fig = Figure(figsize=(10.5, 0.72 * len(runs) + 1.6), layout="constrained")
    fig.patch.set_alpha(0)
    axes = fig.subplots(1, 2, sharex=True, sharey=True)
    for j, (stage, direction) in enumerate(CONVERSIONS.items()):
        ax = axes[j]
        color = theme.series[j]
        ax.patch.set_alpha(0)
        ax.set_xscale("log")
        ax.xaxis.set_major_formatter(StrMethodFormatter("{x:g}"))
        ax.set_axisbelow(True)
        ax.grid(axis="x", color=theme.grid, linewidth=0.6)
        ax.spines[:].set_visible(False)
        ax.tick_params(which="both", color=theme.grid, labelcolor=theme.text_secondary)
        ax.tick_params(axis="y", length=0, labelcolor=theme.text)
        ax.set_title(direction, color=theme.text, fontsize=13, fontweight="bold")
        ax.set_xlabel("Conversion time (ms)", color=theme.text_secondary)
        for i, run in enumerate(runs):
            times = run.result.conversion_seconds(stage)
            if not times:
                continue
            ax.boxplot(
                [t * 1000 for t in times],
                positions=[i],
                widths=0.45,
                orientation="horizontal",
                manage_ticks=False,
                patch_artist=True,
                whis=(5, 95),
                boxprops={"facecolor": color, "edgecolor": color, "alpha": 0.8},
                medianprops={"color": theme.text, "linewidth": 2},
                capprops={"color": color},
                whiskerprops={"color": color, "linewidth": 1.4},
                flierprops={
                    "marker": "o",
                    "markersize": 3,
                    "markeredgewidth": 0,
                    "markerfacecolor": color,
                    "alpha": 0.4,
                },
            )
    axes[0].set_yticks(range(len(runs)), [run.check.short for run in runs])
    axes[0].set_ylim(len(runs) - 0.5, -0.5)
    label_versions(fig, theme, _common_versions(runs))
    return fig
