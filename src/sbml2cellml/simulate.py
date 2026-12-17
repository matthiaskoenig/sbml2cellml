"""Simulation of CellML models with libopencor.

libopencor is part of the `simulate` extra; it is imported when a simulation
runs, so the rest of the package works without it. See `LIBOPENCOR_INSTALL`.
"""

import logging
import math
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from matplotlib import pyplot as plt
from matplotlib.figure import Figure

logger = logging.getLogger(__name__)

#: first column of the timecourse of a model without variable of integration
STEADY_STATE_TIME = "time"
#: name libopencor reads a document from memory under, for a model which is
#: given as text instead of a file
MODEL_URL = "https://sbml2cellml.local/model.cellml"
#: internal steps of the ODE solver between two time points of the output.
#: The 500 of libopencor end the simulation of many models ("mxstep steps
#: taken before reaching tout"), mostly with tight tolerances or few outputs
MAXIMUM_NUMBER_OF_STEPS = 100_000
#: how to install libopencor, the message of the ImportError
LIBOPENCOR_INSTALL = (
    "libopencor is not installed. Install it with the simulate extra, "
    '`pip install "sbml2cellml[simulate]"`, see '
    "https://matthiaskoenig.github.io/sbml2cellml/installation/"
)


class SimulationError(RuntimeError):
    """libopencor reported issues for the file, the document or the run."""


def _libopencor() -> Any:
    """Import libopencor with an installation hint on failure."""
    try:
        import libopencor
    except ImportError as err:
        raise ImportError(LIBOPENCOR_INSTALL) from err
    return libopencor


def _raise_on_issues(what: str, issues: Any) -> None:
    """Raise a SimulationError with the descriptions of the issues, if any."""
    descriptions = [issue.description for issue in issues]
    if descriptions:
        raise SimulationError(f"{what}: " + "; ".join(descriptions))


def _document_text(cellml: str | Path) -> str | None:
    """The document when the model is given as text, `None` for a path.

    Args:
        cellml: path of a CellML file, or the document as a string.

    Returns:
        The document, `None` when `cellml` names a file.
    """
    if isinstance(cellml, Path):
        return None
    return cellml if cellml.lstrip().startswith("<") else None


def _columns(columns: list[str], selections: list[str]) -> list[str]:
    """The columns of the selections, with the first column before them.

    Args:
        columns: the columns of the result, the variable of integration
            first.
        selections: the names of the selected variables, in their order.

    Returns:
        The names of the columns to keep.

    Raises:
        SimulationError: if the result has no column of a selection.
    """
    first = columns[0]
    available = set(columns)
    missing = [name for name in selections if name not in available]
    if missing:
        raise SimulationError(
            "result: the model has no variable " + ", ".join(f"'{m}'" for m in missing)
        )
    return [first] + [name for name in selections if name != first]


def _variable_name(name: str) -> str:
    """Variable name without the `component/` prefix of libopencor."""
    return name.rsplit("/", 1)[-1]


def _scalar(value: Any) -> float:
    """A constant of libopencor as a plain float.

    `task.constant(k)` and `task.computed_constant(k)` return the value
    repeated for every row as a numpy array rather than a single number;
    take the first element in that case.
    """
    if hasattr(value, "__len__"):
        value = value[0]
    return float(value)


def _state_scale(instance: Any) -> float:
    """Smallest nonzero magnitude of the initial value of a state.

    libopencor fills the arrays of the states when it runs, so the initial
    value of a state is the first value of its array.

    Args:
        instance: an instance which has run.

    Returns:
        The smallest nonzero magnitude of an initial state value, `1.0`
        when the model has no state with a finite value other than zero.
    """
    task = instance.tasks[0]
    magnitudes = []
    for index in range(task.state_count):
        values = task.state(index)
        if len(values):
            magnitudes.append(abs(float(values[0])))
    nonzero = [value for value in magnitudes if value > 0.0 and math.isfinite(value)]
    return min(nonzero) if nonzero else 1.0


def _result_frame(
    task: Any,
    times: np.ndarray | None,
    selections: list[str] | None,
    units: dict[str, str] | None,
) -> pd.DataFrame:
    """Copy only requested columns from the task into one owned array.

    Resolve name collisions across the whole model before filtering. The
    time column comes first, even for an empty selection. A steady state
    has a supplied grid and one value per variable.
    """
    full = [STEADY_STATE_TIME if times is not None else task.voi_name]
    readers = []
    for kind in ("state", "algebraic_variable", "constant", "computed_constant"):
        name_of = getattr(task, f"{kind}_name")
        read = getattr(task, kind)
        unit_of = getattr(task, f"{kind}_unit") if units is not None else None
        for k in range(getattr(task, f"{kind}_count")):
            full.append(name_of(k))
            readers.append((read, unit_of, k, kind.endswith("constant")))
    short = [_variable_name(name) for name in full]
    counts = Counter(short)
    names = [
        name if counts[key] > 1 else key for name, key in zip(full, short, strict=True)
    ]
    if len(set(names)) != len(names):
        duplicate = next(name for name, count in Counter(names).items() if count > 1)
        raise SimulationError(f"result: the name '{duplicate}' occurs twice")
    columns = names if selections is None else _columns(names, selections)
    lookup = dict(zip(names[1:], readers, strict=True))
    grid = task.voi if times is None else times
    # Copy each zero-copy view while the instance still owns its storage.
    values = np.empty((len(grid), len(columns)), order="F")
    values[:, 0] = grid
    if units is not None:
        units.clear()
        units[columns[0]] = task.voi_unit if times is None else ""
    for index, name in enumerate(columns[1:], 1):
        read, unit_of, k, constant = lookup[name]
        data = read(k)
        values[:, index] = _scalar(data) if constant or times is not None else data
        if units is not None:
            assert unit_of is not None
            units[name] = unit_of(k)
    return pd.DataFrame(values, columns=columns, copy=False)


def run_timecourse(
    cellml: str | Path,
    selections: list[str] | None = None,
    start: float = 0.0,
    end: float = 1.0,
    steps: int = 100,
    relative_tolerance: float | None = None,
    absolute_tolerance: float | None = None,
    maximum_number_of_steps: int | None = None,
    scale_tolerance: bool = True,
    warmup: bool = False,
    units: dict[str, str] | None = None,
    timings: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Run a uniform timecourse of a CellML model.

    The call is the one of `sbml2cellml.sbmlsim.run_timecourse`, which
    simulates the SBML model of the same conversion: the same arguments in
    the same order, a frame with the variable of integration in the first
    column and the selected variables after it, and the units of the
    columns in `units` when a dictionary is given.

    Args:
        cellml: path of the CellML file, or the document as a string.
        selections: the variables of the result after the variable of
            integration, by name; every variable of the model when `None`.
        start: start time of the output.
        end: end time of the output.
        steps: number of steps, the output has `steps + 1` rows.
        relative_tolerance: relative tolerance of the ODE solver, the
            libopencor default when `None`.
        absolute_tolerance: absolute tolerance of the ODE solver, the
            libopencor default when `None`.
        maximum_number_of_steps: number of internal steps the ODE solver may
            take between two time points of the output,
            `MAXIMUM_NUMBER_OF_STEPS` when `None`.
        scale_tolerance: multiply the absolute tolerance with the smallest
            initial value of a state when it is below one, so that the
            tolerance stays below the states of a model whose values are
            small (`state_scale` of `sbml2cellml.sbmlsim` does the same for
            an SBML model). libopencor gives the initial values of the
            states only after a run, so the model is simulated once with
            the given tolerance first and again with the scaled one; the
            first run is part of the setup.
        warmup: run the model once before the run of the result and keep
            the discarded run out of the integration time. libopencor
            generates the code of a model when it runs it the first time,
            which takes longer than the integration of a small model, so a
            measurement of the integration alone needs it.
        units: filled with the units of every column when a dictionary is
            given, by the name of the column.
        timings: wall times in seconds. `setup` includes the optional warmup.
            `simulate` covers instantiation, the run and issue checks.
            `collect` covers result extraction, the frame and requested units.

    Returns:
        The timecourse with the variable of integration in the first column
        followed by the selections, which are the states, the algebraic
        variables, the constants and the computed constants of the model
        when none are given. A model without a variable of integration (an
        algebraic model, which libopencor solves as a steady state) has the
        same values at every time point, in a first column `time` of the
        requested time points.

    Raises:
        ImportError: if libopencor is not installed.
        SimulationError: if libopencor reports issues, e.g., for a model which
            is not valid or not fully constrained, two result columns get
            the same name, or the model has no variable of a selection.
    """
    entered = time.perf_counter()
    libopencor = _libopencor()
    document_text = _document_text(cellml)
    source = Path(cellml) if document_text is None else Path(MODEL_URL)
    if document_text is None:
        source = source.resolve()
        if not source.is_file():
            raise SimulationError(f"file: '{source}' does not exist")

    file = libopencor.File(str(source))
    if document_text is not None:
        # libopencor reads the document from memory, as it reads a file
        file.contents = list(document_text.encode("utf-8"))
    _raise_on_issues("file", file.issues)
    document = libopencor.SedDocument(file)
    _raise_on_issues("document", document.issues)

    # the timecourse settings of the simulation libopencor created for the
    # file; an algebraic model gets a steady state simulation instead
    simulation = document.simulations[0]
    steady_state = isinstance(simulation, libopencor.SedSteadyState)
    if not steady_state:
        simulation.initial_time = start
        simulation.output_start_time = start
        simulation.output_end_time = end
        simulation.number_of_steps = steps
        if relative_tolerance is not None:
            simulation.ode_solver.relative_tolerance = relative_tolerance
        if absolute_tolerance is not None:
            simulation.ode_solver.absolute_tolerance = absolute_tolerance
        simulation.ode_solver.maximum_number_of_steps = (
            MAXIMUM_NUMBER_OF_STEPS
            if maximum_number_of_steps is None
            else maximum_number_of_steps
        )

    started = time.perf_counter()

    def run() -> Any:
        """Instantiate the document and run it, raising the issues of both."""
        instance = document.instantiate()
        _raise_on_issues("instance", instance.issues)
        instance.run()
        _raise_on_issues("run", instance.issues)
        return instance

    instance = run()
    simulated = time.perf_counter()
    scaled = False
    scale = 1.0 if steady_state or not scale_tolerance else _state_scale(instance)
    if scale < 1.0:
        tolerance = simulation.ode_solver.absolute_tolerance
        if tolerance * scale > 0.0:
            logger.info(
                "scaling the absolute tolerance %g with the smallest initial value "
                "of a state, %g",
                tolerance,
                scale,
            )
            simulation.ode_solver.absolute_tolerance = tolerance * scale
            scaled = True
    if scaled or warmup:
        started = time.perf_counter()
        instance = run()
        simulated = time.perf_counter()

    times = np.linspace(start, end, steps + 1) if steady_state else None
    frame = _result_frame(instance.tasks[0], times, selections, units)
    logger.info(
        "Simulated '%s': %d rows, %d columns", source, steps + 1, len(frame.columns)
    )
    if timings is not None:
        timings["setup"] = started - entered
        timings["simulate"] = simulated - started
        timings["collect"] = time.perf_counter() - simulated
    return frame


def plot_timecourse(
    df: pd.DataFrame, units: dict[str, str] | None = None, show: bool = True
) -> Figure:
    """Plot every column of a timecourse against the first column.

    The frame is the one of `run_timecourse` of either simulator, of this
    module or of `sbml2cellml.sbmlsim`, and the units are the ones they
    fill in when a dictionary is given.

    Args:
        df: timecourse from `run_timecourse`.
        units: units of the columns from `run_timecourse`, no unit in the
            labels when `None`.
        show: call `matplotlib.pyplot.show`.

    Returns:
        The figure.
    """

    def label(name: str) -> str:
        """The name of a column with its unit, when it is known."""
        unit = "" if units is None else units.get(name, "")
        return f"{name} [{unit}]" if unit else name

    fig, ax = plt.subplots(nrows=1, ncols=1)
    voi = df.columns[0]
    for name in df.columns[1:]:
        ax.plot(df[voi], df[name], label=label(name))
    ax.set_xlabel(label(voi))
    ax.set_ylabel("value")
    ax.legend()
    if show:
        plt.show()
    return fig
