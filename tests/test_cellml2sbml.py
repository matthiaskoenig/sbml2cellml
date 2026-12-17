"""Tests of the CellML to SBML conversion."""

from pathlib import Path
from typing import Any

import libcellml
import libsbml
import pytest

from sbml2cellml import cellml2sbml, convert_cellml2sbml, convert_sbml2cellml
from sbml2cellml.cellml import write_model
from sbml2cellml.cellml2sbml import CellML2SBMLConversionError, build_document
from sbml2cellml.rust import Engine
from sbml2cellml.sbml import SBMLValidationError, validate_document
from tests.cellml_models import (
    analyse,
    assignment,
    cn,
    math,
    math_model,
    multi_component_model,
    nla_model,
    reset_model,
    variable,
)
from tests.conftest import DATA_DIR, TEST_MODEL_PATH
from tests.sbml_models import event_model, write_sbml


def parameters(model: libsbml.Model) -> dict[str, libsbml.Parameter]:
    return {p.getId(): p for p in model.getListOfParameters()}


def rules(model: libsbml.Model) -> dict[str, libsbml.Rule]:
    return {r.getVariable(): r for r in model.getListOfRules()}


def initial_assignments(model: libsbml.Model) -> dict[str, str]:
    return {
        ia.getSymbol(): libsbml.formulaToL3String(ia.getMath())
        for ia in model.getListOfInitialAssignments()
    }


def test_convert_test_model(tmp_path: Path) -> None:
    sbml_path = tmp_path / "test_model.xml"
    doc = convert_cellml2sbml(TEST_MODEL_PATH, sbml_path=sbml_path)
    model = doc.getModel()
    assert doc.getLevel() == 3
    assert doc.getVersion() == 2
    assert model.getId() == "test_model"
    assert model.getTimeUnits() == "second"
    assert model.getNumCompartments() == 0
    assert model.getNumSpecies() == 0
    p = parameters(model)
    assert set(p) == {"m", "alpha"}
    assert p["alpha"].getConstant() and p["alpha"].getValue() == 0.05
    assert p["alpha"].getUnits() == "per_second"
    assert not p["m"].getConstant() and p["m"].getValue() == 10.0
    assert p["m"].getUnits() == "kilogram"
    r = rules(model)
    assert set(r) == {"m"}
    assert r["m"].isRate()
    assert libsbml.formulaToL3String(r["m"].getMath()) == "-alpha * m"
    assert model.getUnitDefinition("per_second") is not None
    assert validate_document(doc) == []
    assert sbml_path.is_file()
    assert libsbml.readSBMLFromFile(str(sbml_path)).getModel().getId() == "test_model"


def test_convert_multi_component_model(tmp_path: Path) -> None:
    cellml_path = tmp_path / "multi.cellml"
    write_model(multi_component_model(), cellml_path)
    doc = convert_cellml2sbml(cellml_path)
    model = doc.getModel()
    assert model.getTimeUnits() == "second"
    p = parameters(model)
    assert set(p) == {"k", "cell_x", "x0", "y", "c", "kc", "z", "child_x"}
    # constants
    assert (
        p["k"].getConstant()
        and p["k"].getValue() == 0.1
        and p["k"].getUnits() == "per_second"
    )
    assert (
        p["x0"].getConstant()
        and p["x0"].getValue() == 2.0
        and p["x0"].getUnits() == "mM"
    )
    assert p["kc"].getConstant() and p["kc"].getValue() == 0.5
    # computed constant: constant parameter with an initial assignment
    assert p["c"].getConstant() and not p["c"].isSetValue()
    # states
    assert not p["cell_x"].getConstant() and not p["cell_x"].isSetValue()
    assert p["cell_x"].getName() == "x"
    assert not p["z"].getConstant() and p["z"].getValue() == 1.0
    # algebraic
    assert not p["y"].getConstant() and not p["y"].isSetValue()
    assert not p["child_x"].getConstant()
    ia = initial_assignments(model)
    assert ia == {"cell_x": "x0", "c": "2 dimensionless * k"}
    r = rules(model)
    assert set(r) == {"cell_x", "z", "y", "child_x"}
    assert r["cell_x"].isRate()
    assert libsbml.formulaToL3String(r["cell_x"].getMath()) == "-k * cell_x"
    assert r["z"].isRate()
    assert r["y"].isAssignment()
    assert libsbml.formulaToL3String(r["y"].getMath()) == "2 dimensionless * cell_x"
    assert libsbml.formulaToL3String(r["child_x"].getMath()) == "z"
    assert validate_document(doc) == []


def test_convert_reset_model(tmp_path: Path) -> None:
    cellml_path = tmp_path / "reset.cellml"
    write_model(reset_model(), cellml_path)
    doc = convert_cellml2sbml(cellml_path)
    model = doc.getModel()
    # the two resets share their test variable and their test value, so
    # they fire together and become one event with two assignments
    assert model.getNumEvents() == 1

    # count is only ever written by the second reset, so it must not be
    # constant even though the analyser types it CONSTANT
    p = parameters(model)
    assert not p["count"].getConstant()
    assert p["count"].getValue() == 0.0

    event = model.getEvent(0)
    assert event.getId() == "reset_1"
    assert event.getUseValuesFromTriggerTime()
    trigger = event.getTrigger()
    assert trigger.getPersistent() and trigger.getInitialValue()
    assert libsbml.formulaToL3String(trigger.getMath()) == "m == m_div"
    assert libsbml.formulaToL3String(event.getPriority().getMath()) == "-0"
    assert event.getNumEventAssignments() == 2
    assignment = event.getEventAssignment(0)
    assert assignment.getVariable() == "m"
    assert libsbml.formulaToL3String(assignment.getMath()) == "m / 2 dimensionless"

    count_assignment = event.getEventAssignment(1)
    assert count_assignment.getVariable() == "count"
    assert (
        libsbml.formulaToL3String(count_assignment.getMath())
        == "count + 1 dimensionless"
    )
    assert validate_document(doc) == []


def test_reset_target_on_connected_copy_is_not_constant() -> None:
    """A reset may be declared on a connected copy of a variable living in
    another component; the parameter of the representative must still be
    made non-constant (the reset target is keyed by SBML id, not by
    (component, variable) name)."""
    model = reset_model()
    environment = model.component("environment")
    count = environment.variable("count")
    m = environment.variable("m")

    counter = libcellml.Component("counter")
    model.addComponent(counter)
    count_c = variable(counter, "count_c", "dimensionless", interface="public")
    m_c = variable(counter, "m_c", "kilogram", interface="public")

    count.setInterfaceType("public")
    m.setInterfaceType("public")
    libcellml.Variable.addEquivalence(count, count_c)
    libcellml.Variable.addEquivalence(m, m_c)

    reset = libcellml.Reset()
    reset.setOrder(2)
    reset.setVariable(count_c)
    reset.setTestVariable(m_c)
    reset.setTestValue(math(assignment("m_c", cn("7", "kilogram"))))
    reset.setResetValue(
        math(assignment("count_c", f"<apply><plus/><ci>count_c</ci>{cn('1')}</apply>"))
    )
    counter.addReset(reset)

    doc = build_document(model, analyse(model))
    p = parameters(doc.getModel())
    assert not p["count"].getConstant()
    assert validate_document(doc) == []


def test_convert_nla_model_with_the_rust_engine(tmp_path: Path) -> None:
    """An implicit system without a guess becomes two algebraic rules.

    The analyser of libcellml refuses such a model, since it has no initial
    value to start the solver from, which the rust converter does not need:
    SBML writes the system and leaves the guess to the simulator.
    """
    cellml_path = tmp_path / "nla.cellml"
    write_model(nla_model(), cellml_path)
    doc = convert_cellml2sbml(cellml_path)
    model_sbml: libsbml.Model = doc.getModel()
    rules = [r for r in model_sbml.getListOfRules() if r.isAlgebraic()]
    assert [libsbml.formulaToL3String(r.getMath()) for r in rules] == [
        "x + y - 4 dimensionless",
        "x - y - 2 dimensionless",
    ]
    assert validate_document(doc) == []


def test_convert_nla_model_with_the_python_engine_raises(tmp_path: Path) -> None:
    cellml_path = tmp_path / "nla.cellml"
    write_model(nla_model(), cellml_path)
    with pytest.raises(
        CellML2SBMLConversionError, match="cannot be analysed"
    ) as excinfo:
        convert_cellml2sbml(cellml_path, engine="python")
    assert "x" in str(excinfo.value) and "y" in str(excinfo.value)


def _dae_model_path(tmp_path: Path) -> Path:
    """`a = x` with an initial value of `a`, which libcellml reads as implicit."""
    cellml_path = tmp_path / "dae.cellml"
    model = math_model({"a": "<ci>x</ci>"})
    # with an initial value (the guess of the solver) `a = x` is implicit
    model.component("main").variable("a").setInitialValue(1.0)
    write_model(model, cellml_path)
    return cellml_path


def test_convert_dae_model_has_an_algebraic_rule(tmp_path: Path) -> None:
    """An implicit equation becomes the algebraic rule `0 = left - right`."""
    doc = convert_cellml2sbml(_dae_model_path(tmp_path), engine="python")
    model_sbml: libsbml.Model = doc.getModel()
    rules = [r for r in model_sbml.getListOfRules() if r.isAlgebraic()]
    assert [libsbml.formulaToL3String(r.getMath()) for r in rules] == ["a - x"]
    a: libsbml.Parameter = model_sbml.getParameter("a")
    assert a.getConstant() is False and a.getValue() == 1.0
    assert model_sbml.getRuleByVariable("x").isRate()
    assert validate_document(doc) == []


def test_dae_model_is_an_assignment_rule_with_the_rust_engine(tmp_path: Path) -> None:
    """`a = x` determines `a`, which the rust converter writes as a rule.

    The variable has an initial value, which the analyser of libcellml
    takes for the guess of an implicit equation; the equation determines
    `a` explicitly, so the rust converter writes an assignment rule and
    leaves the initial value out, since the rule holds at every time.
    """
    doc = convert_cellml2sbml(_dae_model_path(tmp_path))
    model_sbml: libsbml.Model = doc.getModel()
    rule = model_sbml.getRuleByVariable("a")
    assert rule.isAssignment()
    assert libsbml.formulaToL3String(rule.getMath()) == "x"
    a: libsbml.Parameter = model_sbml.getParameter("a")
    assert a.getConstant() is False and not a.isSetValue()
    assert validate_document(doc) == []


def test_convert_with_imports() -> None:
    doc = convert_cellml2sbml(DATA_DIR / "import_parent.cellml")
    model = doc.getModel()
    p = parameters(model)
    assert set(p) == {"m", "k"}
    assert rules(model)["m"].isRate()
    assert model.getUnitDefinition("per_second") is not None
    assert validate_document(doc) == []


def test_convert_a_cellml_1_0_model() -> None:
    doc = convert_cellml2sbml(DATA_DIR / "decay_cellml_1_0.cellml")
    model = doc.getModel()
    assert model.getId() == "decay"
    assert set(parameters(model)) == {"k", "x"}
    assert rules(model)["x"].isRate()
    assert libsbml.formulaToL3String(rules(model)["x"].getMath()) == "-k * x"
    assert model.getUnitDefinition("per_second") is not None
    assert validate_document(doc) == []


def test_coupled_rate_equations_are_refused() -> None:
    # the analyser of libcellml reads a model whose rate equations give the
    # rate of a state through the rate of another as an ODE model without
    # any equation, cellml/libcellml#1531; the conversion refuses it
    # instead of writing states which stay at their initial value
    with pytest.raises(CellML2SBMLConversionError, match="no equation for the rate"):
        convert_cellml2sbml(DATA_DIR / "coupled_rates.cellml")


def test_derivative_in_an_expression_becomes_rate_of() -> None:
    model = math_model({"v": "<apply><diff/><bvar><ci>t</ci></bvar><ci>x</ci></apply>"})
    doc = build_document(model, analyse(model), {})
    model_sbml = doc.getModel()
    rule = rules(model_sbml)["v"]
    assert rule.isAssignment()
    assert libsbml.formulaToL3String(rule.getMath()) == "rateOf(x)"
    assert validate_document(doc) == []


def test_convert_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CellML2SBMLConversionError, match="does not exist"):
        convert_cellml2sbml(tmp_path / "missing.cellml")


def test_convert_invalid_cellml_raises(tmp_path: Path) -> None:
    path = tmp_path / "invalid.cellml"
    path.write_text(
        '<?xml version="1.0"?><model xmlns="http://www.cellml.org/cellml/2.0#" name="bad">'
        '<component name="c"><variable name="x" units="second"/>'
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><apply><eq/><ci>x</ci><ci>y</ci></apply></math>'
        "</component></model>"
    )
    with pytest.raises(CellML2SBMLConversionError, match="analysed"):
        convert_cellml2sbml(path)


def test_convert_model_id_avoids_variable_collision() -> None:
    model = reset_model()
    model.setName("m")
    doc = build_document(model, analyse(model))
    assert validate_document(doc) == []
    model_sbml = doc.getModel()
    assert model_sbml.getId() == "m_2"
    p = parameters(model_sbml)
    assert "m" in p


def test_build_document_is_consistent_and_detects_injected_error() -> None:
    model = reset_model()
    doc = build_document(model, analyse(model))
    assert validate_document(doc) == []
    # an assignment rule on the constant alpha makes the document inconsistent
    rule = doc.getModel().createAssignmentRule()
    rule.setVariable("alpha")
    rule.setMath(libsbml.parseL3Formula("1"))
    assert validate_document(doc)


def test_validate_raises_on_inconsistent_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`convert_cellml2sbml` raises `SBMLValidationError` on an inconsistent
    document when `validate` is set, but `validate=False` still writes it."""
    path = tmp_path / "test_model.cellml"
    path.write_text(TEST_MODEL_PATH.read_text(encoding="utf-8"), encoding="utf-8")

    real_build_document = cellml2sbml.build_document

    def inconsistent_build_document(
        model: libcellml.Model, analyser_model: Any, records: Any = None
    ) -> libsbml.SBMLDocument:
        doc = real_build_document(model, analyser_model, records)
        rule = doc.getModel().createAssignmentRule()
        rule.setVariable("alpha")
        rule.setMath(libsbml.parseL3Formula("1"))
        return doc

    monkeypatch.setattr(cellml2sbml, "build_document", inconsistent_build_document)

    with pytest.raises(SBMLValidationError):
        convert_cellml2sbml(path, engine="python")

    out = tmp_path / "out.xml"
    convert_cellml2sbml(path, sbml_path=out, validate=False, engine="python")
    assert out.is_file()


def units_model(rhs_by_variable: dict[str, str]) -> libcellml.Model:
    """`math_model` with the custom units `mM` and `avogadro`, which is the
    name of an SBML unit kind and cannot be the id of a unit definition."""
    model = math_model(rhs_by_variable)
    mM = libcellml.Units("mM")
    mM.addUnit("mole", "milli")
    mM.addUnit("litre", "", -1.0)
    rate = libcellml.Units("avogadro")
    rate.addUnit("mM")
    rate.addUnit("second", "", -1.0)
    model.addUnits(mM)
    model.addUnits(rate)
    return model


def test_number_units() -> None:
    """The units of the numbers are part of the SBML math, by SBML unit id."""
    model = units_model(
        {
            "a": f"<apply><plus/><apply><times/>{cn('2', 'mM')}<ci>x</ci></apply>"
            f"{cn('3', 'avogadro')}{cn('1', 'second')}</apply>",
            "b": f"<apply><times/>{cn('2')}<ci>x</ci></apply>",
        }
    )
    doc = build_document(model, analyse(model))
    r = rules(doc.getModel())
    assert (
        libsbml.formulaToL3String(r["a"].getMath())
        == "2 mM * x + (3 avogadro_2 + 1 second)"
    )
    assert libsbml.formulaToL3String(r["b"].getMath()) == "2 dimensionless * x"
    assert libsbml.formulaToL3String(r["x"].getMath()) == "k * x"
    assert validate_document(doc) == []


def test_number_units_e_notation_and_same_equation_twice() -> None:
    """Equations which only differ in the units of their numbers keep them."""
    model = units_model(
        {
            "a": '<cn cellml:units="mM" type="e-notation">1<sep/>3</cn>',
            "b": '<cn cellml:units="second" type="e-notation">1<sep/>3</cn>',
        }
    )
    doc = build_document(model, analyse(model))
    assert initial_assignments(doc.getModel()) == {"a": "1000 mM", "b": "1000 second"}


def test_number_units_of_a_swapped_equation() -> None:
    """The analyser may reorder an equation: the units are found by value."""
    model = units_model({})
    component = model.component(0)
    variable(component, "a", "mM")
    component.setMath(
        component.math()
        + math(
            f"<apply><eq/><apply><plus/>{cn('2', 'mM')}{cn('3', 'mM')}</apply>"
            "<ci>a</ci></apply>"
        )
    )
    model.linkUnits()
    doc = build_document(model, analyse(model))
    formulas = {
        **initial_assignments(doc.getModel()),
        **{
            key: libsbml.formulaToL3String(rule.getMath())
            for key, rule in rules(doc.getModel()).items()
        },
    }
    assert formulas["a"] in ("2 mM + 3 mM", "a - (2 mM + 3 mM)", "2 mM + 3 mM - a")


def test_reset_number_units_use_the_unit_ids() -> None:
    model = reset_model()
    rate = libcellml.Units("item")
    rate.addUnit("kilogram", "", 1.0, 0.5)
    model.addUnits(rate)
    reset = model.component(0).reset(0)
    reset.setResetValue(
        math(assignment("m", f"<apply><minus/><ci>m</ci>{cn('2', 'item')}</apply>"))
    )
    doc = build_document(model, analyse(model))
    event = doc.getModel().getEvent(0)
    assert (
        libsbml.formulaToL3String(event.getEventAssignment(0).getMath())
        == "m - 2 item_2"
    )
    assert validate_document(doc) == []


@pytest.mark.parametrize("engine", ["python", "rust"])
def test_roundtrip_of_an_event(tmp_path: Path, engine: Engine) -> None:
    """The event of the SBML model fires again after the roundtrip."""
    sbml_path = tmp_path / "events.xml"
    cellml_path = tmp_path / "events.cellml"
    roundtrip_path = tmp_path / "events_roundtrip.xml"
    write_sbml(sbml_path, event_model())
    convert_sbml2cellml(sbml_path, cellml_path=cellml_path)
    convert_cellml2sbml(cellml_path, sbml_path=roundtrip_path, engine=engine)
    model = libsbml.readSBMLFromFile(str(roundtrip_path)).getModel()
    assert model.getParameter("e1_trigger") is None
    assert model.getRule("e1_trigger") is None
    assert model.getNumEvents() == 1
    event = model.getEvent(0)
    assert event.getNumEventAssignments() == 1
    assert event.getEventAssignment(0).getVariable() == "k1"
    # the condition of the trigger variable is the trigger of the event again
    trigger = libsbml.formulaToL3String(event.getTrigger().getMath())
    assert trigger.startswith("time > 10")


def test_a_single_argument_plus_is_written_without_the_operator(
    tmp_path: Path,
) -> None:
    """MathML allows `plus(x)`, which is `x`: both engines write the value."""
    cellml_path = tmp_path / "single.cellml"
    model = math_model({"a": "<apply><plus/><ci>x</ci></apply>"})
    write_model(model, cellml_path)
    for engine in ("python", "rust"):
        doc = convert_cellml2sbml(cellml_path, engine=engine, validate=False)
        rules = [
            libsbml.formulaToL3String(rule.getMath())
            for rule in doc.getModel().getListOfRules()
        ]
        assert "x" in rules, (engine, rules)
        assert not any("plus(" in rule for rule in rules), (engine, rules)


def test_resets_of_different_triggers_stay_apart(tmp_path: Path) -> None:
    """Only the resets which fire together become one event."""
    model = reset_model()
    component = model.component("environment")
    other = variable(component, "other", "dimensionless", 3.0)
    reset = libcellml.Reset()
    reset.setVariable(component.variable("count"))
    reset.setTestVariable(other)
    reset.setOrder(2)
    reset.setTestValue(math(assignment("other", cn("3"))))
    reset.setResetValue(math(assignment("count", cn("0"))))
    component.addReset(reset)
    cellml_path = tmp_path / "two.cellml"
    write_model(model, cellml_path)
    model_sbml = convert_cellml2sbml(cellml_path).getModel()
    assert model_sbml.getNumEvents() == 2
    assignments = [
        event.getNumEventAssignments() for event in model_sbml.getListOfEvents()
    ]
    assert assignments == [2, 1]
