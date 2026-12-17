"""SBML to CellML to SBML roundtrips, checked by simulation.

The SBML side runs with sbmlsim-core (see `tests/simulators.py`), the CellML
side with libopencor; both are part of the dev extra and the module is
skipped without them.
"""

from pathlib import Path

import libsbml
import numpy as np
import pytest

from sbml2cellml import convert_cellml2sbml, convert_sbml2cellml
from sbml2cellml.sbml import document_to_string
from tests.conftest import MODELS_DIR, TEST_MODEL_PATH
from tests.sbml_models import event_model, simple_model, write_sbml
from tests.simulators import simulate_sbml

pytest.importorskip("sbmlsim_core")

END = 100.0
STEPS = 10


def test_roundtrip_glimepiride_liver(tmp_path: Path) -> None:
    original_doc = libsbml.readSBMLFromFile(str(MODELS_DIR / "glimepiride_liver.xml"))
    original_model = original_doc.getModel()
    dose_species = original_model.getSpecies("gli_ext")
    if dose_species is None:
        print([s.getId() for s in original_model.getListOfSpecies()])
        raise AssertionError("glimepiride_liver.xml has no 'gli_ext' species.")
    dose_species.setInitialConcentration(0.01)
    sbml_path = tmp_path / "liver_dosed.xml"
    libsbml.writeSBMLToFile(original_doc, str(sbml_path))

    cellml_path = tmp_path / "liver.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    doc = convert_cellml2sbml(cellml_path)

    original = original_model
    roundtrip = doc.getModel()
    original_ids = (
        {c.getId() for c in original.getListOfCompartments()}
        | {s.getId() for s in original.getListOfSpecies()}
        | {p.getId() for p in original.getListOfParameters()}
        # every reaction is a variable of its rate
        | {r.getId() for r in original.getListOfReactions()}
    )
    assert {p.getId() for p in roundtrip.getListOfParameters()} == original_ids

    species_with_reactions = {
        ref.getSpecies()
        for reaction in original.getListOfReactions()
        for ref in list(reaction.getListOfReactants())
        + list(reaction.getListOfProducts())
    }
    rate_rules = {r.getVariable() for r in roundtrip.getListOfRules() if r.isRate()}
    original_rate_rules = {
        r.getVariable() for r in original.getListOfRules() if r.isRate()
    }
    assert rate_rules == species_with_reactions | original_rate_rules

    # the species of the original are concentrations or amounts; the roundtrip
    # parameters carry the same quantity, so the timecourses agree
    selections = sorted(s.getId() for s in original.getListOfSpecies())
    expected = simulate_sbml(
        sbml_path.read_text(),
        [
            f"[{s}]"
            if original.getSpecies(s).getHasOnlySubstanceUnits() is False
            else s
            for s in selections
        ],
        start=0.0,
        end=END,
        steps=STEPS,
    )
    result = simulate_sbml(
        document_to_string(doc), selections, start=0.0, end=END, steps=STEPS
    )
    assert np.abs(expected).max() > 0
    np.testing.assert_allclose(result, expected, rtol=1e-4, atol=1e-8)


def test_roundtrip_test_model(tmp_path: Path) -> None:
    """The SBML of test_model.cellml simulates like the CellML in libopencor."""
    pytest.importorskip("libopencor")
    from sbml2cellml.simulate import run_timecourse

    doc = convert_cellml2sbml(TEST_MODEL_PATH)
    result = simulate_sbml(
        document_to_string(doc), ["m"], start=0.0, end=END, steps=STEPS
    )
    df = run_timecourse(TEST_MODEL_PATH, start=0.0, end=END, steps=STEPS)
    np.testing.assert_allclose(result[:, 0], df["m"].to_numpy(), rtol=1e-4)


def test_roundtrip_simple_model(tmp_path: Path) -> None:
    """A decaying concentration species in a compartment of size 2 round-trips."""
    sbml_path = write_sbml(tmp_path / "simple.xml", simple_model())
    cellml_path = tmp_path / "simple.cellml"
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    doc = convert_cellml2sbml(cellml_path)
    expected = simulate_sbml(
        sbml_path.read_text(), ["[S1]", "S2"], start=0.0, end=10.0, steps=10
    )
    result = simulate_sbml(
        document_to_string(doc), ["S1", "S2"], start=0.0, end=10.0, steps=10
    )
    assert expected[0, 0] == 10.0 and expected[-1, 0] < 1.0  # S1 really decays
    np.testing.assert_allclose(result, expected, rtol=1e-4, atol=1e-8)


def test_output_at_the_event_time_survives_roundtrip(tmp_path: Path) -> None:
    """The output at a time >= threshold trigger includes the assignment."""
    model = event_model()
    model.getParameter("k1").setConstant(False)
    model.getEvent(0).getTrigger().setMath(libsbml.parseL3Formula("time >= 10"))
    path = write_sbml(tmp_path / "event.xml", model)
    cellml = tmp_path / "event.cellml"
    convert_sbml2cellml(path, cellml)
    doc = convert_cellml2sbml(cellml)
    expected = simulate_sbml(path.read_text(), ["k1"], start=0.0, end=20.0, steps=20)
    actual = simulate_sbml(
        document_to_string(doc), ["k1"], start=0.0, end=20.0, steps=20
    )
    assert expected[9, 0] != expected[10, 0] == 2.0
    np.testing.assert_array_equal(actual, expected)


def test_the_two_simulators_take_the_same_call() -> None:
    """Both `run_timecourse` functions have the same arguments in order."""
    import inspect
    from collections.abc import Callable
    from typing import Any

    from sbml2cellml.sbmlsim import run_timecourse as sbml_timecourse
    from sbml2cellml.simulate import run_timecourse as cellml_timecourse

    def arguments(function: Callable[..., Any]) -> list[tuple[str, object]]:
        parameters = list(inspect.signature(function).parameters.values())
        return [(p.name, p.default) for p in parameters[1:] if p.name != "base_path"]

    sbml_arguments = arguments(sbml_timecourse)
    cellml_arguments = arguments(cellml_timecourse)
    assert sbml_arguments == cellml_arguments
    assert [name for name, _ in sbml_arguments][:4] == [
        "selections",
        "start",
        "end",
        "steps",
    ]
