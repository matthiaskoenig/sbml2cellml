"""Tests of the libopencor simulation.

Skipped when libopencor is not installed, see docs/installation.md.
"""

from pathlib import Path

import libsbml
import matplotlib
import numpy as np
import pytest

from sbml2cellml import astnodes, convert_sbml2cellml
from sbml2cellml.cellml import write_model
from sbml2cellml.simulate import SimulationError, plot_timecourse, run_timecourse
from tests.cellml_models import algebraic_model, underconstrained_model
from tests.conftest import MODELS_DIR, TEST_MODEL_PATH
from tests.sbml_models import (
    analytic_time_model,
    growing_compartment_model,
    quotient_model,
    simple_model,
    small_state_model,
    stoichiometry_math_model,
    symbol_ids_model,
    write_sbml,
)

pytest.importorskip("libopencor")
matplotlib.use("Agg")


def test_run_timecourse_test_model() -> None:
    units: dict[str, str] = {}
    df = run_timecourse(TEST_MODEL_PATH, start=0.0, end=50.0, steps=10, units=units)
    assert list(df.columns) == ["t", "m", "alpha"]
    assert len(df) == 11
    assert df["t"].iloc[0] == 0.0
    assert df["t"].iloc[-1] == 50.0
    assert df["m"].iloc[0] == 10.0
    assert np.all(np.diff(df["m"].to_numpy()) < 0)
    assert (df["alpha"] == 0.05).all()
    assert units == {"t": "second", "m": "kilogram", "alpha": "per_second"}


def test_run_timecourse_liver(tmp_path: Path) -> None:
    cellml_path = tmp_path / "liver.cellml"
    convert_sbml2cellml(MODELS_DIR / "glimepiride_liver.xml", cellml_path=cellml_path)
    units: dict[str, str] = {}
    df = run_timecourse(cellml_path, end=10.0, steps=10, units=units)
    assert df.columns[0] == "time"
    assert len(df) == 11
    # every species is a state or an algebraic variable of the CellML model
    m_sbml = libsbml.readSBMLFromFile(
        str(MODELS_DIR / "glimepiride_liver.xml")
    ).getModel()
    for species in m_sbml.getListOfSpecies():
        assert species.getId() in df.columns
    # compartments are constants of the CellML model
    assert "Vli" in df.columns
    assert set(units) == set(df.columns)


def test_run_timecourse_invalid_model_raises(tmp_path: Path) -> None:
    """The issues of the libopencor analyser become a SimulationError."""
    cellml_path = tmp_path / "underconstrained.cellml"
    write_model(underconstrained_model(), cellml_path)
    with pytest.raises(SimulationError, match="variable 'k' in component 'main'"):
        run_timecourse(cellml_path)


def test_run_timecourse_kidney_assignment_rules(tmp_path: Path) -> None:
    """The targets of the assignment rules follow their rules at every time."""
    cellml_path = tmp_path / "kidney.cellml"
    convert_sbml2cellml(MODELS_DIR / "glimepiride_kidney.xml", cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=100.0, steps=10)
    assert np.allclose(df["egfr"], df["f_renal_function"] * df["egfr_healthy"])
    assert np.allclose(df["crcl"], df["egfr"] * df["BSA"] / 1.73 * 1.1)


def test_run_timecourse_applies_stoichiometry(tmp_path: Path) -> None:
    """S1 -> S2 with stoichiometry 2 of S1: d[S1]/dt = -2 k1 [S1] / cell."""
    model_sbml = simple_model("stoichiometry")
    model_sbml.getReaction("r1").getReactant(0).setStoichiometry(2.0)
    sbml_path = write_sbml(tmp_path / "stoichiometry.xml", model_sbml)
    cellml_path = tmp_path / "stoichiometry.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(
        cellml_path,
        end=4.0,
        steps=8,
        relative_tolerance=1e-10,
        absolute_tolerance=1e-12,
    )
    expected = 10.0 * np.exp(-2 * 0.5 / 2.0 * df["time"])
    assert np.allclose(df["S1"], expected, rtol=1e-6)


def test_run_timecourse_applies_a_stoichiometry_math(tmp_path: Path) -> None:
    """The product of `S1 -> n S2` with the `<stoichiometryMath>` `n = 2 f`.

    `d[S2]/dt = 6 k1 [S1]` with `f = 3`, so `[S2]` grows by six times what
    `[S1]` loses.
    """
    sbml_path = write_sbml(tmp_path / "stoichiometry.xml", stoichiometry_math_model())
    cellml_path = tmp_path / "stoichiometry.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(
        cellml_path,
        end=4.0,
        steps=8,
        relative_tolerance=1e-10,
        absolute_tolerance=1e-12,
    )
    s1 = 10.0 * np.exp(-0.5 * df["time"])
    assert np.allclose(df["S1"], s1, rtol=1e-6)
    assert np.allclose(df["S2"], 6.0 * (10.0 - s1), rtol=1e-6)


def test_run_timecourse_truncates_an_integer_division(tmp_path: Path) -> None:
    """`quotient(-7, 3)` is -2 in the CellML model, the truncation of MathML.

    The floored division of libsbml would give -3; libopencor computes the
    `piecewise` of the ceiling and the floor which the conversion writes.
    """
    sbml_path = write_sbml(tmp_path / "quotient.xml", quotient_model())
    cellml_path = tmp_path / "quotient.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=1.0, steps=1)
    assert df["negative"].tolist() == [-2.0, -2.0]
    assert df["positive"].tolist() == [2.0, 2.0]


def test_run_timecourse_algebraic_model(tmp_path: Path) -> None:
    """Without a variable of integration the values are the same at all times."""
    cellml_path = tmp_path / "algebraic.cellml"
    write_model(algebraic_model(), cellml_path)
    units: dict[str, str] = {}
    df = run_timecourse(cellml_path, start=0.0, end=10.0, steps=5, units=units)
    assert df["time"].tolist() == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    assert df["a"].tolist() == [2.0] * 6
    assert df["b"].tolist() == [4.0] * 6
    assert set(units) == set(df.columns)


def test_run_timecourse_keeps_the_component_of_a_clashing_name(
    tmp_path: Path,
) -> None:
    """A variable `time` of an algebraic model keeps its component."""
    model = algebraic_model()
    model.component(0).variable("a").setName("time")
    model.component(0).setMath(
        model.component(0).math().replace("<ci>a</ci>", "<ci>time</ci>")
    )
    cellml_path = tmp_path / "time.cellml"
    write_model(model, cellml_path)
    df = run_timecourse(cellml_path, start=0.0, end=10.0, steps=5)
    # the time points stay `time`, the variable of the component keeps it
    assert df["time"].tolist() == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    assert df["main/time"].tolist() == [2.0] * 6


def test_run_timecourse_boundary_species_is_not_changed_by_reactions(
    tmp_path: Path,
) -> None:
    """S1 (boundary) -> S2: S1 stays 10, S2 = 4 + k1 * S1 * t = 4 + 5 t."""
    model_sbml = simple_model("boundary")
    model_sbml.getSpecies("S1").setBoundaryCondition(True)
    sbml_path = write_sbml(tmp_path / "boundary.xml", model_sbml)
    cellml_path = tmp_path / "boundary.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=4.0, steps=4)
    assert np.allclose(df["S1"], 10.0)
    assert np.allclose(df["S2"], 4.0 + 5.0 * df["time"])


def test_run_timecourse_changing_compartment_keeps_the_amount(tmp_path: Path) -> None:
    """The compartment grows, the reaction moves amount from S1 to S2.

    With cell = 2 exp(0.5 t) and the rate k1 [S1] = 0.5 A1 / cell the amount
    A1 = [S1] cell follows dA1/dt = -0.25 exp(-0.5 t) A1, so
    A1 = 20 exp(0.5 (exp(-0.5 t) - 1)), and S2 gets what S1 loses.
    """
    sbml_path = write_sbml(tmp_path / "growing.xml", growing_compartment_model())
    cellml_path = tmp_path / "growing.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(
        cellml_path,
        end=4.0,
        steps=8,
        relative_tolerance=1e-10,
        absolute_tolerance=1e-12,
    )
    cell = 2.0 * np.exp(0.5 * df["time"])
    amount = 20.0 * np.exp(0.5 * (np.exp(-0.5 * df["time"]) - 1.0))
    assert np.allclose(df["cell"], cell, rtol=1e-6)
    assert np.allclose(df["S1_amount"], amount, rtol=1e-6)
    assert np.allclose(df["S1"], amount / cell, rtol=1e-6)
    assert np.allclose(df["S2"], 4.0 + 20.0 - amount, rtol=1e-6)


def test_run_timecourse_rate_of_in_a_changing_compartment(tmp_path: Path) -> None:
    """rateOf of a concentration: d[S1]/dt = (dA1/dt - [S1] dcell/dt) / cell."""
    model_sbml = growing_compartment_model("growing_rate_of")
    p = model_sbml.createParameter()
    p.setId("rate_s1")
    p.setConstant(False)
    assignment = model_sbml.createAssignmentRule()
    assignment.setVariable("rate_s1")
    assignment.setMath(libsbml.parseL3Formula("rateOf(S1)"))
    sbml_path = write_sbml(tmp_path / "growing_rate_of.xml", model_sbml)
    cellml_path = tmp_path / "growing_rate_of.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=4.0, steps=8)
    # dA1/dt = -k1 [S1], dcell/dt = 0.5 cell
    rate = (-0.5 * df["S1"] - df["S1"] * 0.5 * df["cell"]) / df["cell"]
    assert np.allclose(df["rate_s1"], rate, rtol=1e-6)


def test_run_timecourse_ids_which_are_symbols(tmp_path: Path) -> None:
    """d[NaN]/dt = -k1 [NaN] avogadro / pi = -0.5 [NaN] with the parameter 2."""
    sbml_path = write_sbml(tmp_path / "symbol_ids.xml", symbol_ids_model())
    cellml_path = tmp_path / "symbol_ids.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=4.0, steps=8)
    assert np.allclose(df["NaN"], 10.0 * np.exp(-0.5 * df["time"]), rtol=1e-5)


def test_run_timecourse_negative_number_as_kinetic_law(tmp_path: Path) -> None:
    """The rate -1 of S1 -> S2: d[S1]/dt = -(-1) / cell = 0.5."""
    model_sbml = simple_model("negative_rate")
    klaw: libsbml.KineticLaw = model_sbml.getReaction("r1").getKineticLaw()
    klaw.setMath(astnodes.number(-1.0))
    sbml_path = write_sbml(tmp_path / "negative_rate.xml", model_sbml)
    cellml_path = tmp_path / "negative_rate.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=4.0, steps=4)
    assert np.allclose(df["S1"], 10.0 + 0.5 * df["time"])
    assert np.allclose(df["S2"], 4.0 - df["time"])


def test_run_timecourse_negative_stoichiometry(tmp_path: Path) -> None:
    """The reactant S1 with the stoichiometry -2: d[S1]/dt = 2 k1 [S1] / cell."""
    model_sbml = simple_model("negative_stoichiometry")
    model_sbml.getReaction("r1").getReactant(0).setStoichiometry(-2.0)
    sbml_path = write_sbml(tmp_path / "negative_stoichiometry.xml", model_sbml)
    cellml_path = tmp_path / "negative_stoichiometry.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=2.0, steps=4)
    assert np.allclose(df["S1"], 10.0 * np.exp(0.5 * df["time"]), rtol=1e-5)


def test_run_timecourse_applies_conversion_factors(tmp_path: Path) -> None:
    """The species factor (S1: 2) wins over the model factor (S2: 3).

    d[S1]/dt = -2 k1 [S1] / cell, so [S1] = 10 exp(-0.5 t); the amount S2
    grows three times as fast as the reaction runs.
    """
    model_sbml = simple_model("factors")
    for pid, value in (("cf_model", 3.0), ("cf_s1", 2.0)):
        p = model_sbml.createParameter()
        p.setId(pid)
        p.setValue(value)
        p.setConstant(True)
    model_sbml.setConversionFactor("cf_model")
    model_sbml.getSpecies("S1").setConversionFactor("cf_s1")
    sbml_path = write_sbml(tmp_path / "factors.xml", model_sbml)
    cellml_path = tmp_path / "factors.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(
        cellml_path,
        end=4.0,
        steps=8,
        relative_tolerance=1e-10,
        absolute_tolerance=1e-12,
    )
    s1 = 10.0 * np.exp(-0.5 * df["time"])
    assert np.allclose(df["S1"], s1, rtol=1e-6)
    # S1 lost (10 - s1) * cell / 2 of reaction extent in amount, S2 gains 3 times that
    assert np.allclose(df["S2"], 4.0 + 3.0 * (10.0 - s1) * 2.0 / 2.0, rtol=1e-6)


def test_run_timecourse_rate_of(tmp_path: Path) -> None:
    """rateOf of a reaction species, a rate rule target and a constant."""
    model_sbml = simple_model("rate_of")
    for pid in ("rate_s1", "rate_x", "rate_k1", "x"):
        p = model_sbml.createParameter()
        p.setId(pid)
        p.setConstant(False)
    model_sbml.getParameter("x").setValue(1.0)
    rule = model_sbml.createRateRule()
    rule.setVariable("x")
    rule.setMath(libsbml.parseL3Formula("rateOf(S1)"))  # nested: dx/dt = d[S1]/dt
    for variable, target in (("rate_s1", "S1"), ("rate_x", "x"), ("rate_k1", "k1")):
        assignment = model_sbml.createAssignmentRule()
        assignment.setVariable(variable)
        assignment.setMath(libsbml.parseL3Formula(f"rateOf({target})"))
    sbml_path = write_sbml(tmp_path / "rate_of.xml", model_sbml)
    cellml_path = tmp_path / "rate_of.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(
        cellml_path,
        end=4.0,
        steps=8,
        relative_tolerance=1e-10,
        absolute_tolerance=1e-12,
    )
    # d[S1]/dt = -k1 [S1] / cell = -0.25 [S1]
    assert np.allclose(df["rate_s1"], -0.25 * df["S1"], rtol=1e-6)
    assert np.allclose(df["rate_x"], df["rate_s1"], rtol=1e-6)
    assert np.allclose(df["x"], 1.0 + df["S1"] - 10.0, rtol=1e-6)
    assert np.allclose(df["rate_k1"], 0.0)


def test_run_timecourse_algebraic_rule(tmp_path: Path) -> None:
    """0 = x + S1 - 20 holds at every time point."""
    model_sbml = simple_model("algebraic_rule")
    x = model_sbml.createParameter()
    x.setId("x")
    x.setValue(1.0)
    x.setConstant(False)
    rule = model_sbml.createAlgebraicRule()
    rule.setMath(libsbml.parseL3Formula("x + S1 - 20"))
    sbml_path = write_sbml(tmp_path / "algebraic_rule.xml", model_sbml)
    cellml_path = tmp_path / "algebraic_rule.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, end=4.0, steps=4)
    assert np.allclose(df["x"], 20.0 - df["S1"])
    assert not np.allclose(df["S1"], 10.0)


def test_run_timecourse_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SimulationError):
        run_timecourse(tmp_path / "missing.cellml")


def test_run_timecourse_tolerances() -> None:
    default_df = run_timecourse(TEST_MODEL_PATH, start=0.0, end=50.0, steps=10)
    tight_df = run_timecourse(
        TEST_MODEL_PATH,
        start=0.0,
        end=50.0,
        steps=10,
        relative_tolerance=1e-9,
        absolute_tolerance=1e-12,
    )
    assert np.allclose(tight_df["m"].to_numpy(), default_df["m"].to_numpy(), rtol=1e-6)


def _oscillator(tmp_path: Path) -> Path:
    """x'' = -1e4 x: about 160 oscillations in one output interval of 10."""
    model_sbml = simple_model("oscillator")
    for pid, value, rate in (("x", 1.0, "y"), ("y", 0.0, "-10000 * x")):
        parameter: libsbml.Parameter = model_sbml.createParameter()
        parameter.setId(pid)
        parameter.setValue(value)
        parameter.setConstant(False)
        rule: libsbml.RateRule = model_sbml.createRateRule()
        rule.setVariable(pid)
        rule.setMath(libsbml.parseL3Formula(rate))
    sbml_path = write_sbml(tmp_path / "oscillator.xml", model_sbml)
    cellml_path = tmp_path / "oscillator.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    return cellml_path


def test_run_timecourse_takes_many_steps_between_outputs(tmp_path: Path) -> None:
    """The 500 steps of libopencor between two outputs are not the default."""
    df = run_timecourse(_oscillator(tmp_path), end=10.0, steps=1)
    assert df["x"].iloc[-1] == pytest.approx(np.cos(1000.0), abs=1e-3)


def test_run_timecourse_maximum_number_of_steps(tmp_path: Path) -> None:
    with pytest.raises(SimulationError, match="mxstep steps taken"):
        run_timecourse(
            _oscillator(tmp_path), end=10.0, steps=1, maximum_number_of_steps=500
        )


def test_plot_timecourse() -> None:
    units: dict[str, str] = {}
    df = run_timecourse(TEST_MODEL_PATH, end=10.0, steps=5, units=units)
    fig = plot_timecourse(df, units, show=False)
    ax = fig.axes[0]
    # one line per column other than the variable of integration: m, alpha
    assert len(ax.lines) == 2
    assert ax.get_xlabel() == "t [second]"


def test_run_timecourse_fills_the_timings() -> None:
    timings: dict[str, float] = {}
    run_timecourse(TEST_MODEL_PATH, end=10.0, steps=10, timings=timings)
    assert sorted(timings) == ["collect", "setup", "simulate"]
    assert timings["setup"] > 0.0
    assert timings["simulate"] > 0.0
    assert timings["collect"] > 0.0


def test_run_timecourse_scales_the_absolute_tolerance(tmp_path: Path) -> None:
    """The state of the model is 1e-6, so the tolerance follows it.

    An absolute tolerance of 1e-3 is far above the state, so CVODE accepts
    a trajectory which is orders of magnitude off; with the tolerance
    scaled to 1e-9 the decay is integrated.
    """
    model = small_state_model()
    cellml_path = tmp_path / "small.cellml"
    sbml_path = tmp_path / "small.xml"
    write_sbml(sbml_path, model)
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    scaled = run_timecourse(cellml_path, end=10.0, steps=10, absolute_tolerance=1e-3)
    unscaled = run_timecourse(
        cellml_path,
        end=10.0,
        steps=10,
        absolute_tolerance=1e-3,
        scale_tolerance=False,
    )
    decayed = 1e-6 * np.exp(-10.0)
    assert abs(scaled["A"].iloc[-1] - decayed) < 1e-9
    assert unscaled["A"].iloc[-1] > 100.0 * decayed


def test_run_timecourse_warmup_keeps_the_result() -> None:
    """The discarded run changes nothing but the timings."""
    warm = run_timecourse(TEST_MODEL_PATH, end=10.0, steps=10, warmup=True)
    cold = run_timecourse(TEST_MODEL_PATH, end=10.0, steps=10)
    assert np.array_equal(warm.to_numpy(), cold.to_numpy())


def test_run_timecourse_analytic_model_of_time(tmp_path: Path) -> None:
    """`A = 2 * time` is integrated over time, not solved as a steady state."""
    sbml_path = tmp_path / "analytic.xml"
    cellml_path = tmp_path / "analytic.cellml"
    write_sbml(sbml_path, analytic_time_model())
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    df = run_timecourse(cellml_path, start=0.0, end=10.0, steps=10)
    assert np.allclose(df["A"].to_numpy(), 2.0 * df["time"].to_numpy())
    assert df["time"].iloc[-1] == 10.0


def test_selections_of_the_result() -> None:
    """The call of the SBML side: the selections keep the columns."""
    df = run_timecourse(TEST_MODEL_PATH, ["m"], end=10.0, steps=5)
    assert list(df.columns) == ["t", "m"]
    every = run_timecourse(TEST_MODEL_PATH, end=10.0, steps=5)
    np.testing.assert_allclose(df["m"], every["m"])
    with pytest.raises(SimulationError, match="no variable 'missing'"):
        run_timecourse(TEST_MODEL_PATH, ["missing"], end=10.0, steps=5)


def test_the_model_as_a_document() -> None:
    """A model given as text is simulated as the file of it is."""
    text = TEST_MODEL_PATH.read_text(encoding="utf-8")
    df = run_timecourse(text, ["m"], end=10.0, steps=5)
    from_file = run_timecourse(TEST_MODEL_PATH, ["m"], end=10.0, steps=5)
    np.testing.assert_allclose(df["m"], from_file["m"])


def test_selected_columns_preserve_order_units_and_duplicates() -> None:
    """Only materialize requested data, even when the time is requested too."""
    units = {"old": "stale"}
    df = run_timecourse(TEST_MODEL_PATH, ["alpha", "t", "m", "m"], units=units)
    assert list(df.columns) == ["t", "alpha", "m", "m"]
    assert units == {"t": "second", "alpha": "per_second", "m": "kilogram"}
    np.testing.assert_array_equal(df.iloc[:, 2], df.iloc[:, 3])
    assert list(run_timecourse(TEST_MODEL_PATH, []).columns) == ["t"]


def test_selected_steady_state_broadcasts_one_value(tmp_path: Path) -> None:
    path = tmp_path / "steady.cellml"
    write_model(algebraic_model(), path)
    result = run_timecourse(path, ["b"], start=2, end=4, steps=2)
    assert result.to_dict("list") == {"time": [2, 3, 4], "b": [4, 4, 4]}
