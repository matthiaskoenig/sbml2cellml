"""Simulator functions run inside a `SimulatorWorker`.

Every function imports its simulator lazily, so a worker process loads only
the simulator it is used for. The worker sends a NumPy matrix
as `rows` to avoid boxing every element before interprocess transfer.
`collect_seconds` measures result collection before the transfer.
The wall times are measured inside the simulator wrapper in the worker
process, so they hold no overhead of the harness: `setup_seconds` is
everything a simulator does with the model before it integrates (reading
and converting the file, compiling the model, building the instance) and
`seconds` is the integration itself. Both simulators run the model once
before the run of the result (`warmup`), so that the generation of the code
of a model, which libopencor does when it runs the model the first time, is
part of the setup and not of the integration.
"""

import time
from pathlib import Path
from typing import Any


def simulate_sbml(
    sbml: str,
    selections: list[str],
    start: float,
    end: float,
    steps: int,
    relative_tolerance: float | None = None,
    absolute_tolerance: float | None = None,
    maximum_number_of_steps: int | None = None,
    base_path: str | None = None,
) -> dict[str, Any]:
    """Uniform timecourse of an SBML model with sbmlsim-core.

    Args:
        sbml: SBML document as string.
        selections: selections after `time`, e.g. `S1`, `[S1]`.
        start: start time.
        end: end time.
        steps: number of intervals, the result has `steps + 1` rows.
        relative_tolerance: relative tolerance of the integrator, the
            default of `sbml2cellml.sbmlsim` when `None`.
        absolute_tolerance: absolute tolerance of the integrator, the
            default of `sbml2cellml.sbmlsim` when `None`.
        maximum_number_of_steps: internal steps of the integrator between
            two time points, the default of `sbml2cellml.sbmlsim` when
            `None`.

        base_path: directory the `source` of an external model definition
            of a hierarchical model is resolved from.

    Returns:
        `columns` (the selections with `time` first), `rows`,
        `setup_seconds`, `seconds` and `collect_seconds`.
    """
    from sbml2cellml.sbmlsim import run_timecourse

    timings: dict[str, float] = {}
    df = run_timecourse(
        sbml,
        selections,
        start=start,
        end=end,
        steps=steps,
        relative_tolerance=relative_tolerance,
        absolute_tolerance=absolute_tolerance,
        maximum_number_of_steps=maximum_number_of_steps,
        warmup=True,
        timings=timings,
        base_path=Path(base_path) if base_path is not None else None,
    )
    return {
        "columns": list(df.columns),
        "rows": df.to_numpy(),
        "setup_seconds": timings["setup"],
        "seconds": timings["simulate"],
        "collect_seconds": timings["collect"],
    }


def simulate_cellml(
    cellml_path: str,
    start: float,
    end: float,
    steps: int,
    relative_tolerance: float | None = None,
    absolute_tolerance: float | None = None,
    maximum_number_of_steps: int | None = None,
    selections: list[str] | None = None,
) -> dict[str, Any]:
    """Uniform timecourse of a CellML model with libopencor.

    Args:
        cellml_path: path of the CellML file.
        selections: variables to return after time, all when omitted.
        start: start time.
        end: end time.
        steps: number of intervals.
        relative_tolerance: relative tolerance of the ODE solver, the
            libopencor default when `None`.
        absolute_tolerance: absolute tolerance of the ODE solver, the
            libopencor default when `None`.
        maximum_number_of_steps: internal steps of the ODE solver between
            two time points, the default of `run_timecourse` when `None`.

    Returns:
        `columns` (`time` first, then the selected variables), `rows`,
        `setup_seconds`, `seconds` and `collect_seconds`.
    """
    from sbml2cellml.simulate import run_timecourse

    timings: dict[str, float] = {}
    df = run_timecourse(
        Path(cellml_path),
        selections=selections,
        start=start,
        end=end,
        steps=steps,
        relative_tolerance=relative_tolerance,
        absolute_tolerance=absolute_tolerance,
        maximum_number_of_steps=maximum_number_of_steps,
        warmup=True,
        timings=timings,
    )
    return {
        "columns": list(df.columns),
        "rows": df.to_numpy(),
        "setup_seconds": timings["setup"],
        "seconds": timings["simulate"],
        "collect_seconds": timings["collect"],
    }


def sleep(seconds: float) -> dict[str, Any]:
    """Sleep, for the timeout tests of the worker.

    Args:
        seconds: how long.

    Returns:
        `slept` with the seconds.
    """
    time.sleep(seconds)
    return {"slept": seconds}
