"""Conversion of CellML 2.0 models to SBML level 3 version 2.

The conversion runs in rust (`sbml2cellml.rust`, the crates of `crates/`),
which reads the document and writes the SBML itself, and in python through
libcellml, which this module implements; `rust.ENGINES` names the two and
`convert_cellml2sbml` takes the one to use, `"auto"` by default: the rust
engine, and the python engine for the hierarchical conversion, which rust
does not write, and for a model it refuses. The metadata of the elements is
applied for both engines, since the rust conversion gives the SBML element
of every CellML element with an id. The document of a model whose
components are imported is flattened with libcellml before the rust
converter reads it.

The libcellml analyser classifies the variables and equations of the model
and resolves the connections between components; the converter renders its
model as SBML: every variable is a parameter, states get rate rules,
algebraic variables assignment rules, computed constants initial assignments,
and the resets of the components become events. CellML units become unit
definitions. There are no compartments, species or reactions.

The metadata of an SBML model which `sbml2cellml` wrote next to the CellML
file (`sbml2cellml.metadata`) comes back on the parameters, the unit
definitions and the model.
"""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import libcellml
import libsbml

from sbml2cellml import astnodes, cellml, rust, sbml
from sbml2cellml._cache import ModelCache
from sbml2cellml.metadata import (
    Record,
    apply_event,
    apply_metadata,
    read_metadata,
)
from sbml2cellml.rust import Engine
from sbml2cellml.sbml import SBMLValidationError
from sbml2cellml.sbmlmath import (
    MathConversionError,
    NumberUnits,
    ast_to_sbml,
    count_numbers,
    mathml_to_sbml,
    variable_node,
)
from sbml2cellml.units import UnitsConversionError, add_units, unit_id
from sbml2cellml.variables import (
    ComponentIds,
    VariableIds,
    analyser_variables,
    components,
    equivalence_set,
    sanitize_id,
    unique_sid,
    variable_key,
)

logger = logging.getLogger(__name__)

AstType = libcellml.AnalyserEquationAst.Type  # ty: ignore[missing-attribute]
EquationType = libcellml.AnalyserEquation.Type  # ty: ignore[missing-attribute]
VariableType = libcellml.AnalyserVariable.Type  # ty: ignore[missing-attribute]
ModelType = libcellml.AnalyserModel.Type  # ty: ignore[missing-attribute]
#: model types which can be converted; an implicit (NLA) equation becomes an
#: algebraic rule
SUPPORTED_MODEL_TYPES = (
    ModelType.ODE,
    ModelType.ALGEBRAIC,
    ModelType.DAE,
    ModelType.NLA,
)


class CellML2SBMLConversionError(ValueError):
    """The CellML model cannot be converted."""


#: suffix of the variable `sbml2cellml` writes the trigger of an SBML event
#: as, which the event of its resets takes its id from again
_TRIGGER_SUFFIX = "_trigger"

#: suffix of the file with the metadata, next to the CellML file
METADATA_SUFFIX = ".rdf"

#: name of the SBML package for the hierarchical model composition
COMP_PACKAGE = "comp"


# Metadata records are frozen. Order matters when several ids map to a
# single parameter. Clones have their own error log, populated on each call.
_CONVERTED: ModelCache[
    tuple[str, Engine, tuple[tuple[str, Record], ...]], libsbml.SBMLDocument
] = ModelCache()


def convert_cellml2sbml(
    cellml_path: Path,
    sbml_path: Path | None = None,
    validate: bool = True,
    metadata: bool = True,
    hierarchical: bool = False,
    engine: Engine = "auto",
    *,
    cache: bool = True,
) -> libsbml.SBMLDocument:
    """Convert a CellML file to an SBML document.

    Args:
        cellml_path: path of the CellML file; imports are resolved relative to it.
        sbml_path: path the SBML is written to, not written if `None`.
        validate: check the consistency of the document with libsbml and raise
            if it has errors. For flat output the warning-only unit checks
            are omitted. Run `sbml.validate_document(doc)` for that log.
        metadata: read the metadata from the RDF file next to the CellML file
            (`<stem>.rdf`, see `sbml2cellml.metadata`) when it exists.
        hierarchical: write every component as a submodel of the
            hierarchical model composition package (`comp`,
            `build_hierarchical_document`) instead of one flat model.
        engine: `"rust"` converts with the rust crates
            (`sbml2cellml.rust`), `"python"` with libcellml and the code of
            this module, `"auto"` (the default) with rust and with python
            for the hierarchical conversion, which the rust converter does
            not write, and for a model it refuses.
        cache: reuse a private snapshot for repeated conversions of large,
            self-contained models. Disable to repeat every conversion step.

    Returns:
        The SBML document.

    Raises:
        CellML2SBMLConversionError: if the file does not exist, the imports
            cannot be resolved, the analyser reports errors, the model is not
            an ODE or algebraic model, or a construct is not supported.
        CellMLValidationError: if the file cannot be parsed.
        SBMLValidationError: if `validate` is set and the document has errors.
    """
    cellml_path = Path(cellml_path)
    if not cellml_path.is_file():
        raise CellML2SBMLConversionError(
            f"CellML file does not exist: '{cellml_path}'."
        )
    records = _read_records(cellml_path) if metadata else {}
    text = cellml_path.read_text(encoding="utf-8")
    doc = None
    cache_key = None
    if (
        cache
        and validate
        and not hierarchical
        and "import" not in text
        and _CONVERTED.eligible(text)
    ):
        cache_key = (text, engine, tuple(records.items()))
        cached = _CONVERTED.get(cache_key)
        if cached is not None:
            doc = cached.clone()
            cache_key = None
    if doc is None and engine != "python":
        if hierarchical:
            reason = "the hierarchical conversion is implemented in python only"
            if engine == "rust":
                raise CellML2SBMLConversionError(
                    f"The rust engine cannot convert '{cellml_path}': {reason}"
                )
            logger.info("The python engine converts '%s': %s", cellml_path, reason)
        else:
            try:
                doc = _convert_with_rust(cellml_path, text, records)
            except rust.RustError as err:
                if engine == "rust":
                    raise CellML2SBMLConversionError(
                        f"CellML model of '{cellml_path}' cannot be converted "
                        f"by the rust engine: {err}"
                    ) from err
                logger.warning(
                    "The rust engine refused '%s', converting with python: %s",
                    cellml_path,
                    err,
                )
    if doc is None:
        doc = _convert_with_python(cellml_path, text, records, hierarchical)

    if validate:
        errors = sbml.validate_document(doc, check_units=hierarchical)
        if errors:
            raise SBMLValidationError(
                f"SBML document converted from '{cellml_path}' has "
                f"{len(errors)} errors:\n" + "\n".join(errors)
            )
    if cache_key is not None:
        _CONVERTED.put(cache_key, doc.clone())
    if sbml_path is not None:
        sbml.write_document(doc, sbml_path)
        logger.info("SBML written to '%s'", sbml_path)
    return doc


def _read_records(cellml_path: Path) -> dict[str, Record]:
    """The metadata of the RDF file next to the CellML file, if it exists.

    Args:
        cellml_path: path of the CellML file.

    Returns:
        The record of every element, empty without the file.

    Raises:
        CellML2SBMLConversionError: if the RDF cannot be read.
    """
    metadata_path = cellml_path.with_suffix(METADATA_SUFFIX)
    if not metadata_path.is_file():
        return {}
    try:
        records = read_metadata(metadata_path, cellml_path.name)
    except ValueError as err:
        raise CellML2SBMLConversionError(str(err)) from err
    logger.info("Metadata of %d elements in '%s'", len(records), metadata_path)
    return records


def _convert_with_rust(
    cellml_path: Path, text: str, records: dict[str, Record]
) -> libsbml.SBMLDocument:
    """Convert a CellML file with the rust converter.

    The document is handed over as it is, unless it imports a component or
    units: libcellml flattens such a model first, since the rust crates
    resolve no import and read no file. The conversion gives the SBML
    element of every CellML element with an id, which the metadata of the
    elements is applied to (`_apply_records`).

    Args:
        cellml_path: path of the CellML file.
        text: original contents of the CellML file.
        records: the metadata of the elements, by the id of the CellML
            element.

    Returns:
        The SBML document, read from the text the rust converter writes.

    Raises:
        RustError: if the document cannot be read or converted.
        CellML2SBMLConversionError: if the SBML text cannot be read back.
    """
    # has_imports parses the entire model. Only probe when an import
    # element is possible, including one with a namespace prefix.
    if "import" in text and rust.has_imports(text):
        logger.info("Flattening the imports of '%s' with libcellml", cellml_path)
        text = cellml.model_to_string(_parse_cellml_model(cellml_path, text))
    sbml_text, warnings, mappings = rust.convert_cellml_to_sbml(text)
    for warning in warnings:
        logger.warning("%s", warning)
    doc: libsbml.SBMLDocument = libsbml.readSBMLFromString(sbml_text)
    if doc is None or doc.getModel() is None:
        raise CellML2SBMLConversionError(
            f"The SBML of the rust conversion of '{cellml_path}' cannot be read."
        )
    logger.info(
        "Converted '%s' with the rust engine: model '%s'",
        cellml_path,
        doc.getModel().getId(),
    )
    _apply_records(doc.getModel(), mappings, records)
    return doc


def _apply_records(
    model_sbml: libsbml.Model,
    mappings: list[rust.Mapping],
    records: dict[str, Record],
) -> None:
    """Set the metadata of the elements on the SBML model of a conversion.

    The conversion gives the SBML element of every CellML element with an
    id, which is the subject of its metadata: the model itself, a unit
    definition, the parameter of the equivalence set of a variable or the
    event of the resets of a trigger variable, which takes the delay, the
    priority and the flags of the record (`apply_event`). The id is the
    metaid of the SBML element, as in `_add_metadata` of the python engine,
    and the first record of a parameter wins.

    Args:
        model_sbml: the SBML model of the conversion.
        mappings: the SBML element of every CellML element with an id.
        records: the metadata of the elements, by that id.
    """
    if not records:
        return
    elements: dict[str, libsbml.SBase] = {}
    restored: dict[str, libsbml.Event] = {}
    # libSBML scans the parameter list for each getParameter(id). Avoid
    # indexing the whole model for a sparse sidecar.
    parameters = (
        {p.getId(): p for p in model_sbml.getListOfParameters()}
        if len(records) > 32
        else None
    )
    for cid, kind, sid in mappings:
        if cid not in records:
            continue
        if kind == "event":
            # the trigger variable of an event is a parameter as well, the
            # event takes what a reset cannot express
            record = records.get(cid)
            event: libsbml.Event = model_sbml.getEvent(sid)
            if record is not None and record.event is not None and event is not None:
                restored[cid] = event
            continue
        if cid in elements:
            continue
        element: libsbml.SBase | None
        if kind == "model":
            element = model_sbml
        elif kind == "units":
            element = model_sbml.getUnitDefinition(sid)
        else:
            element = (
                parameters.get(sid)
                if parameters is not None
                else model_sbml.getParameter(sid)
            )
        if element is not None:
            elements[cid] = element

    _restore_events(model_sbml, records, elements, restored)
    applied: set[str] = set()
    for cid, record in records.items():
        element = elements.get(cid)
        if element is None:
            logger.info("Metadata of '%s' has no element in the SBML model", cid)
            continue
        key = f"{element.getTypeCode()}:{element.getId()}"
        if key in applied:
            logger.info("Metadata of '%s' ignored, its parameter has some", cid)
            continue
        applied.add(key)
        apply_metadata(element, record, cid)


def _convert_with_python(
    cellml_path: Path, text: str, records: dict[str, Record], hierarchical: bool
) -> libsbml.SBMLDocument:
    """Convert a CellML file with libcellml and the code of this module.

    Args:
        cellml_path: path of the CellML file.
        text: original contents of the CellML file.
        records: the metadata of the elements.
        hierarchical: whether the components become submodels of `comp`.

    Returns:
        The SBML document.

    Raises:
        CellML2SBMLConversionError: if the model cannot be converted.
    """
    model = _parse_cellml_model(cellml_path, text)
    logger.info("Converting CellML model '%s' from '%s'", model.name(), cellml_path)
    analyser_model = analyse_model(model)
    build = build_hierarchical_document if hierarchical else build_document
    try:
        return build(model, analyser_model, records)
    except (MathConversionError, UnitsConversionError) as err:
        raise CellML2SBMLConversionError(
            f"CellML model '{model.name()}' cannot be converted: {err}"
        ) from err


def read_cellml_model(cellml_path: Path) -> libcellml.Model:
    """Read a CellML file of any version and flatten its imports.

    A CellML 1.0 or 1.1 document, which the models of the Physiome Model
    Repository are, is read in the permissive mode of libcellml, as are the
    files it imports.

    Args:
        cellml_path: path of the CellML file; imports are resolved relative
            to it.

    Returns:
        The model with its imports flattened.

    Raises:
        CellMLValidationError: if the file cannot be parsed.
        CellML2SBMLConversionError: if the imports cannot be resolved.
    """
    cellml_path = Path(cellml_path)
    return _parse_cellml_model(cellml_path, cellml_path.read_text(encoding="utf-8"))


def _parse_cellml_model(cellml_path: Path, text: str) -> libcellml.Model:
    """Parse the original file contents and resolve imports relative to the file."""
    version = cellml.cellml_version(text)
    if version is not None:
        logger.warning(
            "CellML %s model '%s', read in permissive mode", version, cellml_path
        )
    model = cellml.parse_model(text, f"file '{cellml_path}'", strict=version is None)
    return _flatten(model, cellml_path.parent, permissive=version is not None)


def _flatten(
    model: libcellml.Model, base_path: Path, permissive: bool = False
) -> libcellml.Model:
    """Resolve the imports of a model and flatten it, if it has any.

    Args:
        model: the parsed model.
        base_path: directory the imports are resolved from.
        permissive: read the imported files as CellML 1.0 and 1.1 documents
            as well, as the parser of a model of that version does.

    Returns:
        The model with its imports flattened, the model itself when it has
        no imports.
    """
    if not model.hasImports():
        return model
    importer = libcellml.Importer(permissive)
    importer.resolveImports(model, str(base_path))
    issues = [importer.issue(k) for k in range(importer.issueCount())]
    errors = cellml.errors(issues)
    if errors or model.hasUnresolvedImports():
        raise CellML2SBMLConversionError(
            f"Imports of CellML model '{model.name()}' cannot be resolved from "
            f"'{base_path}':\n{cellml.format_issues(errors)}"
        )
    flat = importer.flattenModel(model)
    if flat is None:
        raise CellML2SBMLConversionError(
            f"CellML model '{model.name()}' could not be flattened:\n"
            f"{cellml.format_issues(issues)}"
        )
    logger.info("Resolved and flattened the imports of '%s'", model.name())
    return flat


def analyse_model(model: libcellml.Model) -> Any:
    """Analyse a model, raising on errors and unsupported model types."""
    analyser = libcellml.Analyser()
    analyser.analyseModel(model)
    issues = [analyser.issue(k) for k in range(analyser.issueCount())]
    errors = cellml.errors(issues)
    analyser_model = analyser.analyserModel()
    if errors:
        type_name = (
            libcellml.AnalyserModel.typeAsString(analyser_model.type())
            if analyser_model is not None
            else "unknown"
        )
        raise CellML2SBMLConversionError(
            f"CellML model '{model.name()}' cannot be analysed (type '{type_name}'):\n"
            f"{cellml.format_issues(errors)}"
        )
    model_type = analyser_model.type()
    if model_type not in SUPPORTED_MODEL_TYPES:
        type_name = libcellml.AnalyserModel.typeAsString(model_type)
        raise CellML2SBMLConversionError(
            f"CellML model '{model.name()}' is of type '{type_name}', only ODE, "
            f"DAE, NLA and algebraic models are supported."
        )
    return analyser_model


def _check_rates(model: libcellml.Model, analyser_model: Any) -> None:
    """Check that every state of an analysed model has a rate equation.

    The analyser of libcellml reads a model whose rate equations give the
    rate of a state through the rate of another (`d x / d t = d y / d t +
    1` and `d y / d t = 2 - d x / d t`) as an ODE model without any
    equation at all, and reports no issue
    ([cellml/libcellml#1531](https://github.com/cellml/libcellml/issues/1531));
    its generator crashes on such a model. The conversion would write a
    model whose states stay at their initial value, so it refuses it
    instead.

    Args:
        model: the CellML model, for the message.
        analyser_model: its analyser model.

    Raises:
        CellML2SBMLConversionError: if a state has no rate equation.
    """
    with_equation = {
        equation.state(k).variable().name()
        for i in range(analyser_model.analyserEquationCount())
        if (equation := analyser_model.analyserEquation(i)) is not None
        for k in range(equation.stateCount())
    }
    missing = sorted(
        analyser_model.state(k).variable().name()
        for k in range(analyser_model.stateCount())
        if analyser_model.state(k).variable().name() not in with_equation
    )
    if missing:
        raise CellML2SBMLConversionError(
            f"CellML model '{model.name()}' has no equation for the rate of "
            f"{', '.join(repr(name) for name in missing)}: the analyser of "
            f"libcellml leaves out a rate equation which uses the rate of "
            f"another state (cellml/libcellml#1531)."
        )


def build_document(
    model: libcellml.Model,
    analyser_model: Any,
    records: dict[str, Record] | None = None,
) -> libsbml.SBMLDocument:
    """Build the SBML document of an analysed CellML model.

    Args:
        model: the (flattened) CellML model.
        analyser_model: its analyser model without errors.
        records: metadata by the id of a CellML element
            (`sbml2cellml.metadata.read_metadata`), none when `None`.

    Returns:
        The SBML document, not validated.

    Raises:
        MathConversionError: for a construct which cannot be converted;
            `convert_cellml2sbml` wraps it.
        UnitsConversionError: for units which cannot be converted;
            `convert_cellml2sbml` wraps it.
    """
    doc = libsbml.SBMLDocument(3, 2)
    model_sbml: libsbml.Model = doc.createModel()
    name = model.name() or "model"

    unit_ids = add_units(model, model_sbml)
    ids = VariableIds(analyser_model)

    model_sbml.setId(ids.reserve(name))
    model_sbml.setName(name)

    _check_rates(model, analyser_model)

    voi = analyser_model.voi()
    if voi is not None:
        model_sbml.setTimeUnits(unit_id(voi.variable().units().name(), unit_ids))

    # variables which only a reset writes are not constant, even though the
    # analyser types them CONSTANT or COMPUTED_CONSTANT (they have an
    # `initial_value` and no equation); the reset may be declared on a
    # connected copy of the variable in another component, so the targets
    # are keyed by SBML id, not by (component, variable) name
    reset_targets = {
        ids.id_for(component.reset(k).variable())
        for component in _components(model)
        for k in range(component.resetCount())
    }

    changing = _changing_variables(analyser_model, ids, reset_targets)

    for k in range(analyser_model.stateCount()):
        _add_parameter(
            model_sbml, analyser_model.state(k), ids, unit_ids, constant=False
        )
    for variable in analyser_variables(analyser_model):
        variable_type = variable.type()
        if variable_type == VariableType.EXTERNAL_VARIABLE:
            raise MathConversionError(
                f"External variable '{variable.variable().name()}' is not supported."
            )
        sid = ids.id_for(variable.variable())
        constant = (
            variable_type in (VariableType.CONSTANT, VariableType.COMPUTED_CONSTANT)
            and sid not in changing
        )
        _add_parameter(model_sbml, variable, ids, unit_ids, constant=constant)

    def sbml_unit_id(units_name: str) -> str:
        return unit_id(units_name, unit_ids)

    number_units = NumberUnits(model, ids, sbml_unit_id)
    for k in range(analyser_model.analyserEquationCount()):
        _add_equation(
            model_sbml,
            analyser_model.analyserEquation(k),
            ids,
            number_units,
            changing,
        )

    events = _add_events(model_sbml, model, ids, sbml_unit_id)
    _add_metadata(model_sbml, model, ids, unit_ids, records or {}, events)
    return doc


def _first_variable(node: Any) -> Any | None:
    """First variable of an analyser AST, depth first from the left."""
    if node is None:
        return None
    if node.type() == AstType.CI:
        return node.variable()
    for child in (node.leftChild(), node.rightChild()):
        found = _first_variable(child)
        if found is not None:
            return found
    return None


def _ast_variables(node: Any) -> Iterator[Any]:
    """Every variable of an analyser AST, depth first."""
    if node is None:
        return
    if node.type() == AstType.CI:
        yield node.variable()
    yield from _ast_variables(node.leftChild())
    yield from _ast_variables(node.rightChild())


def _changing_variables(
    analyser_model: Any, ids: VariableIds, reset_targets: set[str]
) -> set[str]:
    """The ids of the variables a reset changes, with what follows them.

    A reset writes its variable, which the analyser does not see: it types
    the variable and everything computed from it as a constant, since no
    equation determines them. Such a variable is no constant of SBML and a
    quantity computed from it is no initial assignment but an assignment
    rule, which holds whenever the reset fired.

    Args:
        analyser_model: the analysed model.
        ids: the SBML id of every variable.
        reset_targets: the ids of the variables a reset writes.

    Returns:
        The ids of the variables a reset writes and of the computed
        constants which use one of them, directly or through another
        computed constant.
    """
    changing = set(reset_targets)
    computed: list[tuple[str, set[str]]] = []
    for k in range(analyser_model.analyserEquationCount()):
        equation = analyser_model.analyserEquation(k)
        if equation.type() not in (
            EquationType.CONSTANT,
            EquationType.COMPUTED_CONSTANT,
        ):
            continue
        ast = equation.ast()
        left = ast.leftChild() if ast is not None else None
        right = ast.rightChild() if ast is not None else None
        if left is None or left.type() != AstType.CI:
            continue
        computed.append(
            (
                ids.id_for(left.variable()),
                {ids.id_for(variable) for variable in _ast_variables(right)},
            )
        )
    grew = True
    while grew:
        grew = False
        for sid, used in computed:
            if sid not in changing and used & changing:
                changing.add(sid)
                grew = True
    return changing


def _equation_component(equation: Any) -> str | None:
    """Name of the component the math of an equation is written in.

    The analyser keeps the variables of the component an equation comes
    from, so the first variable of its left side (the state of an ODE, the
    variable of an assignment, any variable of an implicit equation) names
    the component.

    Args:
        equation: analyser equation.

    Returns:
        The name of the component, `None` for an equation without variables.
    """
    ast = equation.ast()
    if ast is None:
        return None
    side = ast.leftChild() if ast.type() == AstType.EQUALITY else ast
    if side is not None and side.type() == AstType.DIFF:
        side = side.rightChild()
    variable = _first_variable(side)
    if variable is None:
        variable = _first_variable(ast)
    if variable is None or variable.parent() is None:
        return None
    return variable.parent().name()


def _equations_by_component(analyser_model: Any) -> dict[str, list[Any]]:
    """The analyser equations of a model by the component they come from.

    Args:
        analyser_model: model of a libcellml analyser without errors.

    Returns:
        The equations per component name, in the order of the analyser.

    Raises:
        MathConversionError: if an equation belongs to no component.
    """
    by_component: dict[str, list[Any]] = {}
    for k in range(analyser_model.analyserEquationCount()):
        equation = analyser_model.analyserEquation(k)
        name = _equation_component(equation)
        if name is None:
            raise MathConversionError(
                "An equation of the model is not written in a component."
            )
        by_component.setdefault(name, []).append(equation)
    return by_component


def _member_of(component_name: str, variable: Any) -> Any | None:
    """The variable of an equivalence set which lives in a component."""
    for member in equivalence_set(variable):
        if member.parent() is not None and member.parent().name() == component_name:
            return member
    return None


def _computed_names(component: Any, equations: list[Any]) -> set[str]:
    """Names of the variables an equation or a reset of the component writes.

    They become the parameters which are not constant: a state with its rate
    rule, an algebraic variable with its assignment rule, the unknowns of an
    implicit equation and the variable of a reset. A computed constant keeps
    its initial assignment and stays constant, as in the flat conversion.

    Args:
        component: CellML component.
        equations: the analyser equations of that component.

    Returns:
        The names of the variables of the component.
    """
    names: set[str] = set()
    for equation in equations:
        equation_type = equation.type()
        ast = equation.ast()
        if equation_type == EquationType.ODE:
            left = ast.leftChild() if ast is not None else None
            state = left.rightChild() if left is not None else None
            variable = state.variable() if state is not None else None
            if variable is not None:
                names.add(variable.name())
        elif equation_type == EquationType.ALGEBRAIC:
            variable = _first_variable(ast.leftChild() if ast is not None else None)
            if variable is not None:
                names.add(variable.name())
        elif equation_type == EquationType.NLA:
            for analyser_variable in _equation_variables(equation):
                member = _member_of(component.name(), analyser_variable.variable())
                if member is not None:
                    names.add(member.name())
    for k in range(component.resetCount()):
        variable = component.reset(k).variable()
        if variable is not None:
            names.add(variable.name())
    return names


def _add_component_parameters(
    definition: libsbml.Model,
    component: Any,
    equations: list[Any],
    ids: ComponentIds,
    unit_ids: dict[str, str],
    changing: set[str],
) -> None:
    """Add a parameter for every variable of a component to its definition.

    A variable the component computes is not constant, nor is one a reset
    writes or one computed from it (`changing`); the others are: their
    value comes from the model the submodel is used in, through the
    replacement of the variable (`_add_replacements`).

    Args:
        definition: the SBML model definition of the component.
        component: CellML component.
        equations: the analyser equations of that component.
        ids: the local ids of the variables.
        unit_ids: the SBML unit ids by CellML units name.
        changing: the local ids of the variables which change in time
            although no equation of the component determines them.

    Raises:
        MathConversionError: if an initial value names a variable which is
            not part of the component.
    """
    computed = _computed_names(component, equations)
    for k in range(component.variableCount()):
        variable = component.variable(k)
        if ids.is_voi(variable):
            continue
        sid = ids.id_for(variable)
        parameter: libsbml.Parameter = definition.createParameter()
        parameter.setId(sid)
        parameter.setConstant(variable.name() not in computed and sid not in changing)
        parameter.setUnits(unit_id(variable.units().name(), unit_ids))
        if sid != variable.name():
            parameter.setName(variable.name())
        initial = variable.initialValue()
        if not initial:
            continue
        try:
            parameter.setValue(float(initial))
        except ValueError:
            try:
                reference = ids.lookup(component.name(), initial)
            except KeyError as err:
                raise MathConversionError(
                    f"Initial value '{initial}' of variable '{variable.name()}' "
                    f"in component '{component.name()}' is not a variable of "
                    f"that component."
                ) from err
            assignment: libsbml.InitialAssignment = definition.createInitialAssignment()
            assignment.setSymbol(sid)
            node = libsbml.ASTNode(libsbml.AST_NAME)
            node.setName(reference)
            assignment.setMath(node)


def _add_component_resets(
    definition: libsbml.Model,
    component: Any,
    ids: ComponentIds,
    sbml_unit_id: Callable[[str], str],
) -> None:
    """Add an event per group of resets of a component to its definition.

    The resets which share their test variable and their test value become
    one event, as they do in the flat conversion (`_add_events`).
    """
    groups: dict[tuple[str, str], list[Any]] = {}
    for k in range(component.resetCount()):
        reset = component.reset(k)
        key = (reset.testVariable().name(), reset.testValue())
        groups.setdefault(key, []).append(reset)
    for index, group in enumerate(groups.values(), start=1):
        resets = sorted(group, key=lambda reset: reset.order())
        _add_event(definition, component, resets, index, ids, sbml_unit_id)


def _replacement_path(variable: Any) -> list[str]:
    """Names of the components from the top of the model down to a variable."""
    path: list[str] = []
    parent = variable.parent()
    while isinstance(parent, libcellml.Component):
        path.append(parent.name())
        parent = parent.parent()
    path.reverse()
    return path


def _add_replacements(
    parameter: libsbml.Parameter,
    analyser_variable: Any,
    submodels: dict[str, str],
    ids: ComponentIds,
) -> None:
    """Replace the variable of every component by a parameter of the model.

    The parameter of the top level model replaces the parameter of every
    component of the equivalence set, which is what the connections of the
    CellML model say: they are one variable. A variable of a component which
    is encapsulated by another one is addressed through the submodels down
    to it (`comp:sBaseRef`).

    Args:
        parameter: the parameter of the top level model.
        analyser_variable: the analyser variable of the equivalence set.
        submodels: the id of the submodel of a component by component name.
        ids: the local ids of the variables.
    """
    plugin = parameter.getPlugin(COMP_PACKAGE)
    for member in equivalence_set(analyser_variable.variable()):
        path = _replacement_path(member)
        if not path or path[0] not in submodels:
            continue
        replaced: libsbml.ReplacedElement = plugin.createReplacedElement()
        replaced.setSubmodelRef(submodels[path[0]])
        reference: Any = replaced
        for name in path[1:]:
            reference.setIdRef(submodels[name])
            reference = reference.createSBaseRef()
        reference.setIdRef(ids.id_for(member))


def _connected_variables(analyser_model: Any, model: libcellml.Model) -> list[Any]:
    """Analyser variables whose equivalence set spans more than one component.

    They become the parameters of the top level model, which replace the
    parameters of the components. A variable of a single component stays
    inside the model definition of that component, as does the initial value
    which names a variable of the same component.

    Args:
        analyser_model: model of a libcellml analyser without errors.
        model: the CellML model.

    Returns:
        The analyser variables, states first.
    """
    variables = [
        analyser_model.state(k) for k in range(analyser_model.stateCount())
    ] + analyser_variables(analyser_model)
    voi = analyser_model.voi()
    voi_variable = voi.variable() if voi is not None else None
    connected = []
    for analyser_variable in variables:
        variable = analyser_variable.variable()
        if voi_variable is not None and ids_of_set(variable) == ids_of_set(
            voi_variable
        ):
            continue
        components_of_set = {
            member.parent().name()
            for member in equivalence_set(variable)
            if member.parent() is not None
        }
        if len(components_of_set) > 1:
            connected.append(analyser_variable)
    return connected


def ids_of_set(variable: Any) -> frozenset[tuple[str, str]]:
    """Keys of the variables of an equivalence set."""
    return frozenset(variable_key(member) for member in equivalence_set(variable))


def build_hierarchical_document(
    model: libcellml.Model,
    analyser_model: Any,
    records: dict[str, Record] | None = None,
) -> libsbml.SBMLDocument:
    """Build the SBML document of a model, one submodel per component.

    Every component of the CellML model becomes a model definition of the
    hierarchical model composition package (`comp`) with the parameters of
    its variables, the rules of its equations and the events of its resets;
    a component encapsulated by another one is a submodel of the definition
    of that component, the other components are submodels of the model. A
    variable which is connected to a variable of another component is a
    parameter of the model which replaces the parameter of every component
    of the equivalence set, so that the flattened model is the model of
    `build_document`.

    Args:
        model: the (flattened) CellML model.
        analyser_model: its analyser model without errors.
        records: metadata by the id of a CellML element
            (`sbml2cellml.metadata.read_metadata`), none when `None`.

    Returns:
        The SBML document with the comp package, not validated.

    Raises:
        MathConversionError: for a construct which cannot be converted;
            `convert_cellml2sbml` wraps it.
        UnitsConversionError: for units which cannot be converted;
            `convert_cellml2sbml` wraps it.
    """
    namespaces = libsbml.SBMLNamespaces(3, 2, COMP_PACKAGE, 1)
    doc = libsbml.SBMLDocument(namespaces)
    doc.setPackageRequired(COMP_PACKAGE, True)
    document_plugin = doc.getPlugin(COMP_PACKAGE)
    model_sbml: libsbml.Model = doc.createModel()
    name = model.name() or "model"

    unit_ids = add_units(model, model_sbml)
    ids = VariableIds(analyser_model)
    local = ComponentIds(model, analyser_model)
    model_sbml.setId(ids.reserve(name))
    model_sbml.setName(name)
    voi = analyser_model.voi()
    if voi is not None:
        model_sbml.setTimeUnits(unit_id(voi.variable().units().name(), unit_ids))

    def sbml_unit_id(units_name: str) -> str:
        return unit_id(units_name, unit_ids)

    number_units = NumberUnits(model, local, sbml_unit_id)
    local_resets = {
        local.id_for(component.reset(k).variable())
        for component in components(model)
        for k in range(component.resetCount())
    }
    local_changing = _changing_variables(analyser_model, local, local_resets)
    equations = _equations_by_component(analyser_model)
    definitions: dict[str, str] = {}
    used: set[str] = set()
    for component in components(model):
        definitions[component.name()] = unique_sid(
            sanitize_id(f"{component.name()}_component"), used
        )

    submodels: dict[str, str] = {}
    for component in components(model):
        definition = document_plugin.createModelDefinition()
        definition.setId(definitions[component.name()])
        definition.setName(component.name())
        add_units(model, definition)
        component_equations = equations.get(component.name(), [])
        _add_component_parameters(
            definition,
            component,
            component_equations,
            local,
            unit_ids,
            local_changing,
        )
        for equation in component_equations:
            _add_equation(definition, equation, local, number_units, local_changing)
        _add_component_resets(definition, component, local, sbml_unit_id)
        logger.info(
            "'%s' model definition of component '%s' with %d parameters",
            definition.getId(),
            component.name(),
            definition.getNumParameters(),
        )
        for k in range(component.componentCount()):
            child = component.component(k)
            submodel: libsbml.Submodel = definition.getPlugin(
                COMP_PACKAGE
            ).createSubmodel()
            submodel.setId(local.reserve(child.name()))
            submodel.setModelRef(definitions[child.name()])
            submodels[child.name()] = submodel.getId()

    model_plugin = model_sbml.getPlugin(COMP_PACKAGE)
    for k in range(model.componentCount()):
        component = model.component(k)
        submodel = model_plugin.createSubmodel()
        submodel.setId(ids.reserve(component.name()))
        submodel.setModelRef(definitions[component.name()])
        submodels[component.name()] = submodel.getId()

    reset_targets = {
        ids.id_for(component.reset(k).variable())
        for component in components(model)
        for k in range(component.resetCount())
    }
    changing = _changing_variables(analyser_model, ids, reset_targets)
    for analyser_variable in _connected_variables(analyser_model, model):
        sid = ids.id_for(analyser_variable.variable())
        variable_type = analyser_variable.type()
        constant = (
            variable_type in (VariableType.CONSTANT, VariableType.COMPUTED_CONSTANT)
            and sid not in changing
        )
        _add_parameter(model_sbml, analyser_variable, ids, unit_ids, constant=constant)
        _add_replacements(
            model_sbml.getParameter(sid), analyser_variable, submodels, local
        )
    logger.info(
        "Hierarchical model '%s' with %d submodels and %d replaced variables",
        model_sbml.getId(),
        model_plugin.getNumSubmodels(),
        model_sbml.getNumParameters(),
    )
    _add_metadata(model_sbml, model, ids, unit_ids, records or {})
    return doc


def _add_metadata(
    model_sbml: libsbml.Model,
    model: libcellml.Model,
    ids: VariableIds,
    unit_ids: dict[str, str],
    records: dict[str, Record],
    events: dict[str, libsbml.Event] | None = None,
) -> None:
    """Set the metadata on the elements of the SBML model.

    A record belongs to the CellML element with its id: to the parameter of
    a variable (of the equivalence set of the variable, the first record
    wins), to the unit definition of units, or to the model. The id is the
    metaid of the SBML element, it is unique in the CellML model.

    The record of the trigger variable of an event holds what the resets of
    the event cannot express as well, which goes to the event of the resets
    (`apply_event`).
    """
    elements: dict[str, libsbml.SBase] = {}
    if model.id():
        elements[model.id()] = model_sbml
    for k in range(model.unitsCount()):
        units = model.units(k)
        definition = model_sbml.getUnitDefinition(unit_ids.get(units.name(), ""))
        if units.id() and definition is not None:
            elements[units.id()] = definition
    parameters = {p.getId(): p for p in model_sbml.getListOfParameters()}
    for component in _components(model):
        for k in range(component.variableCount()):
            variable = component.variable(k)
            if not variable.id() or variable.id() not in records:
                continue
            try:
                parameter = parameters.get(ids.id_for(variable))
            except KeyError:
                continue  # not part of the analysed model
            if parameter is not None:
                elements[variable.id()] = parameter

    restored = _events_by_id(records, events or {}, ids, model)
    _restore_events(model_sbml, records, elements, restored)

    applied: set[str] = set()
    for cid, record in records.items():
        element = elements.get(cid)
        if element is None:
            logger.info("Metadata of '%s' has no element in the SBML model", cid)
            continue
        key = f"{element.getTypeCode()}:{element.getId()}"
        if key in applied:
            logger.info("Metadata of '%s' ignored, its parameter has some", cid)
            continue
        applied.add(key)
        apply_metadata(element, record, cid)


def _add_parameter(
    model_sbml: libsbml.Model,
    analyser_variable: Any,
    ids: VariableIds,
    unit_ids: dict[str, str],
    constant: bool,
) -> None:
    """Add the parameter of a variable, with its value or initial assignment."""
    variable = analyser_variable.variable()
    sid = ids.id_for(variable)
    parameter: libsbml.Parameter = model_sbml.createParameter()
    parameter.setId(sid)
    parameter.setConstant(constant)
    parameter.setUnits(unit_id(variable.units().name(), unit_ids))
    if sid != variable.name():
        parameter.setName(variable.name())
    logger.info("'%s' parameter for variable '%s'", sid, variable.name())

    initialising = analyser_variable.initialisingVariable()
    if initialising is None or not initialising.initialValue():
        return
    initial = initialising.initialValue()
    try:
        parameter.setValue(float(initial))
    except ValueError:
        # the initial value is the name of another variable of the same component
        try:
            reference = ids.lookup(initialising.parent().name(), initial)
        except KeyError as err:
            raise MathConversionError(
                f"Initial value '{initial}' of variable '{variable.name()}' in "
                f"component '{initialising.parent().name()}' is not a variable of "
                f"that component."
            ) from err
        assignment: libsbml.InitialAssignment = model_sbml.createInitialAssignment()
        assignment.setSymbol(sid)
        node = libsbml.ASTNode(libsbml.AST_NAME)
        node.setName(reference)
        assignment.setMath(node)
        logger.info("%s initialised from '%s'", sid, reference)


def _equation_variables(equation: Any) -> list[Any]:
    """Analyser variables an equation computes: states, then the others by type."""
    return (
        [equation.state(k) for k in range(equation.stateCount())]
        + [
            equation.computedConstant(k)
            for k in range(equation.computedConstantCount())
        ]
        + [
            equation.algebraicVariable(k)
            for k in range(equation.algebraicVariableCount())
        ]
        + [
            equation.externalVariable(k)
            for k in range(equation.externalVariableCount())
        ]
    )


def _add_equation(
    model_sbml: libsbml.Model,
    equation: Any,
    ids: VariableIds,
    number_units: NumberUnits,
    changing: set[str],
) -> None:
    """Add the rule or initial assignment of an equation.

    A computed constant becomes an initial assignment, unless it uses a
    variable a reset writes (`changing`): it changes in time whenever the
    reset fires, so it becomes an assignment rule.
    """
    equation_type = equation.type()
    type_name = libcellml.AnalyserEquation.typeAsString(equation_type)
    names = [variable.variable().name() for variable in _equation_variables(equation)]
    if equation_type == EquationType.EXTERNAL:
        raise MathConversionError(
            f"Equation of type '{type_name}' for {names} is not supported."
        )
    ast = equation.ast()
    units = number_units.units_of(ast)
    if equation_type == EquationType.NLA:
        # an implicit equation is the algebraic rule `0 = residual`; the
        # analyser gives the residual `left - right` of `left = right`
        if ast.type() == AstType.EQUALITY:
            residual = libsbml.ASTNode(libsbml.AST_MINUS)
            residual.addChild(ast_to_sbml(ast.leftChild(), ids, units))
            residual.addChild(ast_to_sbml(ast.rightChild(), ids, units))
        else:
            residual = ast_to_sbml(ast, ids, units)
        algebraic: libsbml.AlgebraicRule = model_sbml.createAlgebraicRule()
        algebraic.setMath(residual)
        logger.info("0 = %s", libsbml.formulaToL3String(residual))
        return
    if ast.type() != AstType.EQUALITY:
        raise MathConversionError(f"Equation for {names} is not an equality.")
    left, right = ast.leftChild(), ast.rightChild()
    if units is not None:
        # the units are those of the whole equation, from the left to the right
        for _ in range(count_numbers(left)):
            next(units, None)
    rhs = ast_to_sbml(right, ids, units)

    if equation_type == EquationType.ODE:
        state = left.rightChild() if left.type() == AstType.DIFF else None
        if state is None or state.type() != AstType.CI:
            raise MathConversionError(
                f"ODE for {names} does not start with a derivative."
            )
        sid = ids.id_for(state.variable())
        rule: libsbml.Rule = model_sbml.createRateRule()
        rule.setVariable(sid)
        rule.setMath(rhs)
        logger.info("d%s/dt = %s", sid, libsbml.formulaToL3String(rhs))
        return

    if left.type() != AstType.CI:
        raise MathConversionError(
            f"Equation of type '{type_name}' for {names} is implicit, only "
            f"'variable = expression' is supported."
        )
    sid = ids.id_for(left.variable())
    if (
        equation_type
        in (
            EquationType.CONSTANT,
            EquationType.COMPUTED_CONSTANT,
        )
        and sid not in changing
    ):
        assignment: libsbml.InitialAssignment = model_sbml.createInitialAssignment()
        assignment.setSymbol(sid)
        assignment.setMath(rhs)
        logger.info("%s = %s (initial assignment)", sid, libsbml.formulaToL3String(rhs))
    elif equation_type in (
        EquationType.CONSTANT,
        EquationType.COMPUTED_CONSTANT,
        EquationType.ALGEBRAIC,
    ):
        rule = model_sbml.createAssignmentRule()
        rule.setVariable(sid)
        rule.setMath(rhs)
        logger.info("%s = %s", sid, libsbml.formulaToL3String(rhs))
    else:
        raise MathConversionError(
            f"Equation of type '{type_name}' for {names} is not supported."
        )


def _components(parent: Any) -> Iterator[Any]:
    """The components of a model or component, recursively (encapsulation)."""
    for k in range(parent.componentCount()):
        component = parent.component(k)
        yield component
        yield from _components(component)


def _add_events(
    model_sbml: libsbml.Model,
    model: libcellml.Model,
    ids: VariableIds,
    sbml_unit_id: Callable[[str], str],
) -> dict[str, libsbml.Event]:
    """Add an event per group of resets of every component.

    The resets of a component which share their test variable and their
    test value fire at the same moment and become one event with one
    assignment each, which is the event `sbml2cellml` wrote them from: SBML
    evaluates the assignments of an event together and applies them at
    once.

    Returns:
        The event of every group, by the id of its test variable, which the
        metadata of the conversion carries the delay and the other
        attributes of the original event in.
    """
    index = 0
    events: dict[str, libsbml.Event] = {}
    for component in _components(model):
        groups: dict[tuple[str, str], list[Any]] = {}
        for k in range(component.resetCount()):
            reset = component.reset(k)
            key = (reset.testVariable().name(), reset.testValue())
            groups.setdefault(key, []).append(reset)
        for group in groups.values():
            index += 1
            resets = sorted(group, key=lambda reset: reset.order())
            test_sid = ids.id_for(resets[0].testVariable())
            events[test_sid] = _add_event(
                model_sbml, component, resets, index, ids, sbml_unit_id
            )
    return events


def _add_event(
    model_sbml: libsbml.Model,
    component: Any,
    resets: list[Any],
    index: int,
    ids: VariableIds,
    sbml_unit_id: Callable[[str], str],
) -> libsbml.Event:
    """Add the event of the resets which fire together.

    The trigger is the equality of the test variable and the test value, or
    the condition of a test variable which is `piecewise(1, condition, 0)`
    (`_condition_of_a_trigger`), the priority the negated order of the
    first reset (CellML applies the lowest order first, SBML the highest
    priority), and every reset sets its variable in an assignment of the
    event. An event of such a trigger takes its name from the test
    variable, `<event>_trigger` of the conversion, so it keeps the id of
    the SBML event it was written from.

    Returns:
        The event.
    """
    first = resets[0]
    test_variable = first.testVariable()
    event: libsbml.Event = model_sbml.createEvent()
    event.setUseValuesFromTriggerTime(True)

    trigger: libsbml.Trigger = event.createTrigger()
    trigger.setPersistent(True)
    trigger.setInitialValue(True)
    value = _reset_expression(
        first.testValue(), test_variable, component, ids, sbml_unit_id
    )
    test_sid = ids.id_for(test_variable)
    condition = _condition_of_a_trigger(model_sbml, test_sid, value)
    event.setId(_event_id(test_sid, index, ids, condition is not None))
    if condition is None:
        condition = libsbml.ASTNode(libsbml.AST_RELATIONAL_EQ)
        condition.addChild(variable_node(test_variable, ids))
        condition.addChild(value)
    trigger.setMath(condition)

    priority: libsbml.Priority = event.createPriority()
    order = libsbml.ASTNode(libsbml.AST_REAL)
    order.setValue(-float(first.order()))
    priority.setMath(order)

    for reset in resets:
        variable = reset.variable()
        assignment: libsbml.EventAssignment = event.createEventAssignment()
        assignment.setVariable(ids.id_for(variable))
        assignment.setMath(
            _reset_expression(
                reset.resetValue(), variable, component, ids, sbml_unit_id
            )
        )
    logger.info(
        "%s: %s == %s -> %s",
        event.getId(),
        test_sid,
        libsbml.formulaToL3String(condition.getChild(1)),
        ", ".join(ids.id_for(reset.variable()) for reset in resets),
    )
    return event


def _event_id(test_sid: str, index: int, ids: VariableIds, is_trigger: bool) -> str:
    """The id of the event of a group of resets.

    Args:
        test_sid: id of the test variable of the resets.
        index: number of the group, for an event without such a trigger.
        ids: the ids of the model, which the id is reserved in.
        is_trigger: whether the test variable is the trigger variable
            `sbml2cellml` writes an SBML event as.

    Returns:
        The id of the SBML event: the id of the event the conversion wrote
        the trigger variable from, else `reset_<index>`.
    """
    if is_trigger and test_sid.endswith(_TRIGGER_SUFFIX):
        name = test_sid[: -len(_TRIGGER_SUFFIX)]
        if name:
            return ids.reserve(name)
    return ids.reserve(f"reset_{index}")


def _events_by_id(
    records: dict[str, Record],
    events: dict[str, libsbml.Event],
    ids: VariableIds,
    model: libcellml.Model,
) -> dict[str, libsbml.Event]:
    """Map the CellML ids with event metadata to their converted events."""
    restored: dict[str, libsbml.Event] = {}
    if not events:
        return restored
    for component in _components(model):
        for k in range(component.variableCount()):
            variable = component.variable(k)
            record = records.get(variable.id())
            if record is None or record.event is None:
                continue
            try:
                event = events.get(ids.id_for(variable))
            except KeyError:
                continue
            if event is None:
                logger.info(
                    "The event of '%s' has no reset in the model", variable.id()
                )
                continue
            restored[variable.id()] = event
    return restored


def _restore_events(
    model: libsbml.Model,
    records: dict[str, Record],
    elements: dict[str, libsbml.SBase],
    restored: dict[str, libsbml.Event],
) -> None:
    """Restore SBML events and remove their unused CellML indicators.

    Keeping a second piecewise switch at exactly the event time can make
    a solver report the pre-event state on that output row. Only remove
    generated indicators identified by the RDF event record. An edited
    model may still use the indicator in another expression.
    """
    if not restored:
        return
    indicators: set[str] = set()
    for cid, event in restored.items():
        record = records[cid].event
        assert record is not None
        apply_event(event, record)
        parameter = elements.get(cid)
        if isinstance(parameter, libsbml.Parameter):
            indicators.add(parameter.getId())
        elements[cid] = event

    used: set[str] = set()
    for element in model.getListOfAllElements():
        if hasattr(element, "getMath"):
            astnodes.collect_names(element.getMath(), libsbml.AST_NAME, used)
    for sid in indicators - used:
        rule = model.getAssignmentRuleByVariable(sid)
        if (
            rule is not None
            and rule.getMath().getType() == libsbml.AST_FUNCTION_PIECEWISE
        ):
            model.removeRuleByVariable(sid)
            model.removeParameter(sid)


def _condition_of_a_trigger(
    model_sbml: libsbml.Model, test_sid: str, value: libsbml.ASTNode
) -> libsbml.ASTNode | None:
    """Condition of a test variable which stands for a trigger.

    `sbml2cellml` writes the trigger of an SBML event as the variable
    `piecewise(1, condition, 0)` and resets when it reaches 1. The
    condition itself is the trigger of the event again, which a simulator
    evaluates as a boolean instead of looking for the root of a step.

    Args:
        model_sbml: the SBML model with the rules of the variables.
        test_sid: id of the test variable of the reset.
        value: the test value of the reset.

    Returns:
        The condition, or `None` when the test variable is no such trigger.
    """
    if not (value.isNumber() and value.getValue() == 1.0):
        return None
    rule: libsbml.Rule = model_sbml.getRule(test_sid)
    if rule is None or not rule.isAssignment() or not rule.isSetMath():
        return None
    math_node: libsbml.ASTNode = rule.getMath()
    if (
        math_node.getType() != libsbml.AST_FUNCTION_PIECEWISE
        or math_node.getNumChildren() != 3
        or not math_node.getChild(0).isNumber()
        or math_node.getChild(0).getValue() != 1.0
        or not math_node.getChild(2).isNumber()
        or math_node.getChild(2).getValue() != 0.0
    ):
        return None
    return math_node.getChild(1).deepCopy()


def _reset_expression(
    mathml: str,
    variable: Any,
    component: Any,
    ids: VariableIds,
    sbml_unit_id: Callable[[str], str],
) -> libsbml.ASTNode:
    """Expression of a test or reset value.

    The MathML is either the expression itself or the equation
    `variable = expression`, in which case the right side is used.
    """
    node = mathml_to_sbml(mathml, component.name(), ids, sbml_unit_id)
    if (
        node.getType() == libsbml.AST_RELATIONAL_EQ
        and node.getNumChildren() == 2
        and node.getChild(0).getType() == libsbml.AST_NAME
        and node.getChild(0).getName() == ids.id_for(variable)
    ):
        return node.getChild(1).deepCopy()
    return node
