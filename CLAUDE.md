# CLAUDE.md

This file provides guidance when working with code in this repository.

## Project

`sbml2cellml` converts SBML models to CellML 2.0 and CellML models to SBML
L3V2 with libsbml and libcellml and simulates the result with libopencor.
The CellML to SBML conversion runs in rust by default (`crates/`, the
module `sbml2cellml._rust`), with the python engine for what it does not
do. Python 3.12 through 3.15 (3.14 in `.python-version`), packaged with
maturin, which builds the rust module into the wheel (version in
`pyproject.toml`, `src/sbml2cellml/__init__.py` and `CITATION.cff`,
bumped together by bump-my-version; the crates are internal and keep the
version `0.0.0`). Runtime dependencies:
`python-libsbml`, `libcellml`, `rich`. The `simulate` extra adds `libopencor`
(CellML), `sbmlsim-core` (SBML), `pandas` and `matplotlib`; the `testsuite`
extra (in `dev`) adds `requests` for the download of the BioModels models,
the cases of the SBML test suite are fetched with `git`.

## Commands

```bash
uv sync --extra dev             # environment, includes libopencor
uv run pre-commit install

pytest                          # all tests (parallel, pytest-xdist)
pytest tests/test_sbml2cellml.py::test_simple_model_initial_values
tox r -e py3.14                 # tests from uv.lock via tox-uv
tox r -e ty                     # type check
tox run-parallel                # py3.14 and ty, run before opening a pull request

ruff check
ruff format
uvx ty check

uv run python scripts/build_wasm.py      # the module of the online converter into docs/converter/
uv run python scripts/build_simulation.py # the modules of sbmlsim-core (compiler, engine, mathlib) into docs/roundtrip/simulation/
uv run python scripts/build_simulator_models.py # the models of the online simulator into docs/simulator/ (local only, needs the caches of the BioModels and the Physiome check)
uv run zensical build --clean --strict   # docs into site/
uv run python scripts/llms_txt.py
uv run zensical serve

sbml2cellml model.xml -o model.cellml
cellml2sbml model.cellml -o model.xml

uv run sbml2cellml-testsuite run        # full SBML test suite, writes testsuite/results.json, docs/testsuite.md and docs/images/testsuite*.svg
tox r -e testsuite                      # gating test against the committed results (SBML2CELLML_TESTSUITE=1), python 3.14 only, as in CI

# local only, not in CI (about 20 minutes, the models are cached in ~/.cache/sbml2cellml/biomodels)
tox r -e biomodels                      # the run below in the locked environment with python 3.14
uv run sbml2cellml-biomodels run        # curated BioModels selection, writes biomodels/results.json, docs/biomodels.md and docs/images/biomodels*.svg
uv run sbml2cellml-biomodels update     # refresh the committed selection biomodels/models.json
uv run sbml2cellml-biomodels report     # rerender docs/biomodels.md and the figures from the results file

# local only, not in CI (the workspaces are cloned into ~/.cache/sbml2cellml/physiome)
tox r -e physiome                       # the run below in the locked environment with python 3.14
uv run sbml2cellml-physiome run         # curated Physiome selection, writes physiome/results.json, docs/physiome.md and docs/images/physiome*.svg
uv run sbml2cellml-physiome update      # refresh the committed selection physiome/models.json
uv run sbml2cellml-physiome report      # rerender docs/physiome.md and the figures from the results file

uv run sbml2cellml-overview             # render docs/models.md, docs/benchmarks.md and docs/images/benchmarks*.svg from the three results files, rerun after any check

# the rust workspace (issue #68), checked by the `rust` workflow
cargo test                              # the tests of crates/cellml over the CellML fixtures
cargo clippy --all-targets              # lints, denied in the workspace
cargo fmt --check
cargo build --release                   # target/release/cellml-info, cellml-convert, cellml-write, sbml-convert
cargo clippy -p sbml2cellml-python       # the module is no default member of the workspace
cargo build --target wasm32-unknown-unknown -p sbml2cellml-cellml
cargo build --profile wasm --target wasm32-unknown-unknown -p sbml2cellml-wasm   # the module of the online converter

# local only, needs the release build and the physiome cache
uv run python scripts/cellml_parity.py       # the rust reader against libcellml over the corpus
uv run python scripts/cellml_write_parity.py # the rust writer against libcellml over the corpus
uv run python scripts/cellml2sbml_parity.py  # the rust converter against the python converter
uv run python scripts/sbml2cellml_parity.py  # the rust forward converter against the python converter (--corpus models|suite|biomodels|all)
uv run python scripts/convert_benchmark.py   # the two engines of cellml2sbml over the corpus, writes docs/images/convert_benchmark*.svg
uv run python scripts/convert_benchmark.py --direction sbml2cellml  # the two engines of sbml2cellml, writes docs/images/convert_benchmark_cellml*.svg
```

`develop` is the default branch and takes every change through a pull request; the rulesets in `.github/rulesets/` (applied with `apply.sh`) require the `tests`, `ruff`, `ty` and `docs` checks. Continuous integration is kept minimal: `tests` runs `py3.14` on linux, macos and windows, every workflow cancels a superseded run (`cancel-in-progress: true`), uv caches packages and interpreters, dependabot runs monthly. A workflow runs on a push to `develop` and `main` and on every pull request whatever its base, so a pull request stacked on another one is checked as well. `main` tracks the latest release and the `sync-main` job copies the tagged files onto the previous release snapshot with a fast-forward push. Release steps are in `docs/development.md`: release branch, `uvx bump-my-version bump [major|minor|patch]` (updates `__init__.py` and `CITATION.cff`, no tag), release notes in `docs/release-notes/`, pull request, tag on `develop` after the merge.

## Architecture

- `sbml2cellml.py`: `convert_sbml2cellml(sbml_path, cellml_path=None,
  validate=True, metadata=True, engine="auto")`. The engines are the ones of
  `cellml2sbml` (`rust.Engine`/`rust.ENGINES`, `--engine` of both commands):
  `"rust"` converts with `sbml2cellml.rust` (`_convert_with_rust`: the text
  of the file, or the document libsbml wrote when it flattened a
  hierarchical model, the CellML text parsed back with libcellml, `_set_ids`
  for the ids the metadata points at and `_rust_elements` for the SBML
  element of every CellML element, which the rust conversion gives as its
  `origins`),
  `"python"` with libsbml, libcellml and this module
  (`_convert_with_python`, which also gives the SBML element of every CellML
  element for the metadata), and `"auto"`, the default, takes rust and
  converts with python when the rust converter refuses the model (a
  recursive function definition, an event rust does not write); a formula
  CellML cannot express (a `delay`, a `factorial` of a variable, a `rateOf`
  the conversion could not replace) is refused by both engines, so no
  document libcellml cannot read is written.
  A hierarchical model is flattened first (`sbml.flatten_comp`, with the
  directory of the file as the base path of an external model definition),
  so the submodels become part of the CellML model.
  One CellML component `sbml`, one variable per compartment, parameter and
  species plus `time`. `_variable_units` gives the variables their units when
  the unit annotation of the SBML model is complete (all or nothing: unset
  SBML units are unknown, not dimensionless), else all are `dimensionless`
  with a warning. The calls of function definitions
  are expanded first with libsbml's `expandFunctionDefinitions` conversion and
  the initial assignments evaluated to initial values with
  `expandInitialAssignments` (both skipped with a warning when a function is
  recursive, libsbml crashes on it when read from a file). libsbml leaves an
  initial assignment it evaluates to NaN: `_assign_nan` sets the variable to
  NaN when libsbml knows all of the formula (`_is_known`), so the NaN is its
  value and not the sign of a formula libsbml cannot evaluate; initial
  assignments without math are dropped before. libsbml evaluates
  formulas `_without_rate_rules` in the model (initial assignments, algebraic
  rules at the start): it takes the rate rule of a variable without a value
  yet for its value and crashes when the rate depends on the variable.
  Assignment rules
  become equations
  (their targets get no initial value), rate rules and kinetic laws
  differential equations; a concentration species
  gets its reaction terms divided by the compartment. A concentration
  species in a compartment which changes in time (`_changing`: the target of
  a rate or algebraic rule, of an event assignment, or of an assignment rule
  which uses time or a
  changing variable; not an assignment rule of constants such as a volume
  from a body weight) and which no rule determines gets a second variable
  `<species>_amount` (`_amounts`, `unique_sid`) with the reaction terms and
  the initial amount, and the equation `species = amount / compartment`:
  SBML keeps the amount when the size changes; a species a rate rule
  determines gets the amount when an event sets the size of its compartment
  (`_rate_rules_of_amounts`: the rule gives the rate of the concentration,
  which the amount integrates as `rate * compartment + species *
  rateOf(compartment)`, so the amount does not change when the size jumps),
  where a size a rule gives changes continuously and both forms are the same
  equations. `rateOf` of such a species is
  `(dA/dt - S * rateOf(C)) / C` (`_Formulas.derivatives`). The initial size
  of a compartment an assignment rule sets is evaluated by libsbml
  (`_value_at_start`). The local parameters of
  a kinetic law become variables `<reaction>_<parameter>` (`unique_sid`).
  Kinetic laws are multiplied with the stoichiometry (no factor for 1) and do
  not change boundary species, the sum is multiplied with the conversion
  factor of the species or model; a
  species reference with an id is a variable of its stoichiometry, the
  `<stoichiometryMath>` of a reference of level 1 or 2 the variable
  `__stoichiometry_<reaction>_<role>_<index>` with the formula as its
  equation (`_stoichiometries`, the name of the reader of sbmlsim-core; a
  formula which is a number is the stoichiometry itself), every
  reaction with a kinetic law a variable of its rate (`<reaction id> =
  kinetic law`), which the equations of its species use. A model without rate rules,
  reactions and uses of time gets no `time` variable (CellML knows the
  variable of integration only from a differential equation); `simulate`
  runs such an algebraic model as a steady state. A model whose formulas
  use time without a differential equation gets the state `time_state`
  (`_Formulas.time_state`) with `d time_state / d time = 1`, so time is the
  variable of integration. The variable of integration is `time` unless a
  compartment, species, parameter, reaction or species reference has that
  id (`_variable_ids`, `_Formulas.time_id`, the `time_id` of the mathml
  helpers). Events become resets (`_collect_events`, `_Event`,
  `_add_resets`): a variable `<event>_trigger` with the equation
  `piecewise(1, trigger, 0)` and one reset per event assignment, which
  fires when the trigger variable reaches 1 (an event with a delay is
  skipped with a warning; the assignment of a species with an `_amount`
  variable resets the amount). An unset initial value is the value a
  simulator of the SBML model takes (`_initial_value`): 0 for the initial
  amount of a species, 1 for a compartment size, a stoichiometry and a
  parameter. `_collect_formulas` gathers
  all formulas before the initial assignments are evaluated (they do not
  depend on initial values) and replaces `rateOf(x)` by the right-hand side
  of the equation of `x`, also in the initial assignments. An algebraic rule
  becomes `0 = formula`: `_match_algebraic_rules` finds the variable it
  determines, `_solve_algebraic_rules` solves it at the start (libsbml
  evaluates, secant method) for the solver guess and compartment sizes, and
  `_constants_of_algebraic_rules` turns the other initial values of the rule
  into equations, since libcellml takes any variable with an initial value in
  an implicit equation for its unknown. An infinite or NaN value of
  a variable which is not a state becomes an equation. Algebraic
  rules, unevaluated initial assignments and unset initial values are logged
  as warnings. The generated CellML is a fixed contract: tests compare the
  structure and the validity of the example models.
- `cellmlunits.py`: `CellMLUnits` converts every unit definition to CellML
  units (scale to prefix, a power of ten multiplier too, any other multiplier
  `m` to `m^exponent`: CellML applies the exponent to the prefix only; `item`
  as new base units, `avogadro` as dimensionless units) and finds the units of
  compartments, parameters, species (substance per size for a concentration,
  the identical unit definition of the model or new `a_per_b` units) and
  reaction rates (extent per time), with the built-in units of level 1 and 2.
- `mathml.py`: libsbml renders formulas as MathML documents; the helpers strip
  the declaration and `math` element, map `sbml:units` to `cellml:units` with
  the CellML name of the units (`units` callable),
  make every number a real with units (`dimensionless` when it has none),
  replace the time symbol by the variable of integration (`time_id`, `time`
  by default) and avogadro by its value (`normalize_math`), replace the
  operators CellML does not have (`simplify_operators`: an n-ary relation by
  the conjunction of its pairs, `quotient` by the truncation of the division
  towards zero (`piecewise(ceiling(a / b), a / b < 0, floor(a / b))`, the
  integer division of the OpenMath dictionary the MathML of SBML follows),
  `implies` by `not a or b`, an n-ary operator with less than two arguments
  by its value (`max(a)` is `a`, `_SINGLE_ARGUMENT_OPERATORS`: the
  generator of libcellml 0.7.2 crashes on a unary min or max), the
  factorial of a constant by its value
  (`_factorial_value`)) and wrap the equations into the component math.
  `miscompiled_not` finds a `not` whose operand is no variable and no
  number, which the generator of libcellml 0.7.2 writes without
  parentheses (`!voi > 5.5` for `not(t > 5.5)`): the formula is written as
  the model has it and the conversion warns, since the document is valid
  and only the C code of libcellml, which libopencor compiles, is wrong.
  A formula which CellML 2.0 cannot express (`unsupported_operator`: a
  `delay`, a `factorial` of a variable, a `rateOf` the conversion could not
  replace; table 2.1 of the specification has none of the three, and CellML
  has no gamma and no history of a variable either) raises `MathMLError`
  instead of being written, so no document libcellml cannot read leaves the
  converter, with or without the validation. The
  formulas are written as the SBML model has them, negations included:
  libcellml 0.7.2 generates `-(-2.0*a)` for `-((-2) * a)`, which compiles
  (0.7.1 generated `--2.0*a`, a decrement in C).
- `astnodes.py`: construction of formulas as libsbml ASTs (`name`, `number`,
  `apply`, `signed_sum`; `text` for logs only). The converter never turns a
  formula into text and back: the L3 parser reads an id such as `avogadro`,
  `pi`, `NaN` or `true` as the symbol of that name. The formulas of
  `_Formulas` are the ASTs of the model (copies), the mathml helpers take an
  AST (or text, for callers outside the converter).
- `metadata.py`: the names, notes, SBO terms, CV terms and history of the
  SBML elements as RDF/XML next to the CellML file (`<stem>.rdf`, subjects
  `<cellml file>#<id>`), since CellML 2.0 allows no metadata in the model.
  `Record` per element, `collect_metadata`/`write_metadata` for
  `sbml2cellml`, `read_metadata`/`apply_metadata` for `cellml2sbml`. The RDF
  is the dialect of SBML annotations: libsbml writes it from a scratch
  level 3 element (`_terms`, so level 2 models give the same RDF) and parses
  it back through `setAnnotation`; name `dcterms:title`, notes
  `dcterms:description` XML literal, SBO term the first `bq*:is` with a
  single SBO resource. `_set_ids` of `sbml2cellml.py` gives the model, the
  variables (`id` = name) and the units (`units_<name>`) their ids,
  `_metadata_elements` maps them to the SBML elements, `_write_metadata`
  removes the file of an earlier conversion when the model has no metadata.
  `cellml2sbml._add_metadata` applies a record to the parameter of the
  equivalence set of the variable, the unit definition or the model, with
  the CellML id as metaid. `EventRecord` is what a reset of CellML cannot
  express (`event_record`, `_event_lines`, `_event_of`, `apply_event`): the
  delay and the priority of an SBML event as MathML (the calls of the
  function definitions expanded, as the conversion expands them everywhere)
  and the flags `initialValue`, `persistent` and
  `useValuesFromTriggerTime`, written as `<sbml2cellml:event>` under the
  subject of the trigger variable of the event in the namespace
  `SBML2CELLML_NS`, which `cellml2sbml` applies to the event of the
  conversion again.
- `cellml.py`: libcellml `Parser`, `Printer`, `Validator` and `Analyser`
  wrappers; issues are returned, `errors()` filters level `ERROR`,
  `CellMLValidationError`. `cellml_version` reads the CellML version from
  the namespace of a document (`None` for 2.0), `read_model(path,
  strict=True)` parses a 1.0 or 1.1 document with `strict=False`, the
  permissive mode which maps it to the CellML 2.0 structures.
- `simulate.py`: libopencor timecourse; the library is imported inside
  `run_timecourse` so the package works without it. Both simulators take the
  same call (`tests/test_roundtrip.py` asserts the signatures):
  `run_timecourse(model, selections=None, start=0.0, end=1.0, steps=100,
  relative_tolerance=None, absolute_tolerance=None,
  maximum_number_of_steps=None, scale_tolerance=True, warmup=False,
  units=None, timings=None)` gives a frame with the variable of integration
  in the first column and the selections after it (every variable of the
  model without them), never a selection of its own, with the units of the
  columns in `units` and the wall time in `timings` when a dictionary is
  given; the model is a file or the document as text (libopencor reads a
  document from memory, `MODEL_URL`), and `plot_timecourse(df, units=None)`
  plots the frame of either simulator. The settings are applied
  to `document.simulations[0]`, with `MAXIMUM_NUMBER_OF_STEPS` (100000) internal
  solver steps between two time points instead of the 500 of libopencor.
  The absolute tolerance is scaled with the smallest initial value of a
  state as on the SBML side (`_state_scale`, `scale_tolerance`): libopencor
  fills the arrays of the states only when it runs, so a model whose states
  are small is run once with the given tolerance and again with the scaled
  one, and the first run counts as setup. `timings` takes the wall time of
  `setup` and `simulate`. A result column is the name of the variable
  without the `component/` prefix of libopencor, or the full name when more
  than one variable of the model has that name (`_result_names`), so a model
  of many components keeps its variables apart. Issues raise
  `SimulationError`.
- `sbmlsim.py`: sbmlsim-core timecourse of an SBML model (path or text), the
  library is imported inside `run_timecourse` as well, whose call is the one
  of `simulate.py` (`_column_units` gives the units of the columns: the
  `timeUnits` of the model, the substance units of an amount, substance over
  size for a concentration and the extent over the time for the rate of a
  reaction). `compilable_sbml`
  gives the compiler what it reads: level 1 and 2 are converted to L3V2
  (strictly, else without the strict check and with a warning: libsbml
  refuses a strict conversion over issues without mathematics, e.g. the
  `outside` attribute of level 2) and a model which requires `comp` is
  flattened with libsbml. `load_model` converts, compiles (`optimize=True`,
  the results are the same and the module is smaller) and loads a model and
  keeps it by the hash of its text (`MODEL_CACHE_SIZE`), so the same model
  is neither converted nor compiled twice in a process, as libopencor
  caches a CellML file; an instance is per simulation. Every field of a
  request of `simulation/1` is explicit (`solver_settings`), the `Runtime`
  is created once per process (`runtime`; a model is native code built
  with the C compiler of the machine, `load_compiled`, and the runtime
  caches the library across processes), `[S1]`
  selects a concentration. The states of the solver are amounts, so
  `run_timecourse` multiplies the absolute tolerance with the smallest
  initial value of a state when it is below one (`state_scale` over the
  states of the compiled description and the initial values of the loaded
  model, as roadrunner does): the amounts of a model with a small
  compartment are below the tolerance otherwise and CVODE accepts any
  trajectory (`scale_tolerance=False` switches it off). `timings` takes the
  wall time of the phases, `setup` (conversion, compilation, loading,
  nothing of it for a cached model) and `simulate`.
- `cellml2sbml.py`: `convert_cellml2sbml(cellml_path, sbml_path=None,
  validate=True, metadata=True, hierarchical=False, engine="auto")`.
  `Engine`/`ENGINES` are the engines of the conversion (`--engine` of the
  CLI): `"rust"` converts with `sbml2cellml.rust` (`_convert_with_rust`:
  the document text, flattened with libcellml first when
  `rust.has_imports`, the SBML text read back with libsbml and
  `_apply_records` for the metadata of the elements (issue #102), which
  the conversion gives the SBML element of every CellML element with an id
  for, as the python engine's `_add_metadata` finds them),
  `"python"` with libcellml and this module (`_convert_with_python`), and
  `"auto"`, the default, takes rust and converts with python for the
  hierarchical conversion, which rust does not write, and for a model it
  refuses. The
  python engine is
  analyser driven: parameters by variable type, rules by equation type, initial
  assignments for computed constants and variable-referenced initial values,
  implicit (NLA) equations as algebraic rules,
  the resets of one test variable and test value one event with one
  assignment per reset (`_add_events`, `_add_event`, ordered by `order`,
  the trigger `eq` and the priority `-order`, the id of the SBML event the
  trigger variable was written from, `_event_id`), imports flattened
  with `Importer`. A reset whose test variable is
  `piecewise(1, condition, 0)` and whose test value is 1, as `sbml2cellml`
  writes an event, gives the event the condition as its trigger
  (`_condition_of_a_trigger`): a simulator evaluates it as a boolean
  instead of looking for the root of a step. The metadata of the trigger
  variable gives the event its delay, its priority and the flags of SBML
  (`_apply_events` with `metadata.apply_event`), which the resets do not
  carry. A variable a reset writes is no constant, and neither is one
  computed from it (`_changing_variables`, the fixed point over the
  computed constants of the analyser): the equation of such a variable
  becomes an assignment rule and no initial assignment, since it changes
  whenever the reset fires. `read_cellml_model` reads a
  file of any CellML version (1.0 and 1.1 in the permissive mode of
  libcellml, `cellml.cellml_version`) and flattens its imports,
  `analyse_model` analyses it; both are also used by the Physiome check.
  `hierarchical=True` (`--hierarchical`) writes the components as SBML comp
  submodels instead of one flat model (`build_hierarchical_document`): one
  `modelDefinition` per component (id `<component>_component`, the
  parameters named by `variables.ComponentIds`), an encapsulated component
  a submodel of its parent, every equivalence set of more than one variable
  a parameter of the main model with a `ReplacedElement` per member
  (`_replacement_path` nests the `SBaseRef` chain along the encapsulation).
  The flattened hierarchical model is the flat conversion of the same
  model, which `tests/test_hierarchical.py` asserts.
- `rust.py`: the wrapper of the module `sbml2cellml._rust`
  (`crates/python`, built by maturin into the package):
  `convert_cellml_to_sbml` (the SBML text, the warnings and the SBML
  element of every CellML element with an id, which the conversion gives as
  its `mappings`),
  `convert_sbml_to_cellml` (the CellML text and the warnings, with the name
  of the model for a document whose model has no id), `cellml_version`,
  `has_imports`, `RustError` for a document the reader or the converter
  refuses, and `Engine`/`ENGINES`, the engines of both conversions. `_rust.pyi` is the signature of the module for
  the type checker.
- `variables.py`: `VariableIds` gives one SBML id per equivalence set, a
  component prefix on name clashes; `ComponentIds` one namespace per
  component for the hierarchical conversion, `components(parent)` iterates
  the components of a model recursively; `unique_sid` adds a numeric suffix for
  colliding ids (parameters, unit definitions, the model id and event ids);
  `VariableIds.reserve` reserves an id outside the variables (model, events).
- `sbmlmath.py`: analyser AST to libsbml AST, nested piecewise flattened,
  `mathml_to_sbml` for reset maths. The analyser AST has no units of numbers:
  `NumberUnits` reads them from the MathML of the components and finds the
  equation of an AST by its variables and numbers (in order, else by value).
- `units.py`: CellML to SBML: standard units by name, custom units expanded to
  base kinds (prefix to scale, multiplier `m` to `m^(1/exponent)`), the factor
  of a reference to custom units folded into the first unit, new base units
  `item` as the unit kind.
- `sbml.py`: libsbml helpers, `validate_document` returns error messages, unit
  problems are warnings. `flatten_comp` flattens the submodels of a
  hierarchical model with `CompFlatteningConverter` (`basePath` for an
  external model definition) and returns the document written and read
  again, since an element taken from an external model definition keeps a
  pointer into the document which was freed (libsbml segfaults in
  `setModelHistory` otherwise); `None` when the document does not use
  `comp`.
- `cli.py`: argparse, `[project.scripts]` entry point; `_build_parser` is
  what both commands share, `--engine` among it.
- `crates/` (rust, issue #68: the reader and the converter in rust, so a
  conversion is fast and runs in a browser next to sbmlsim-core, whose
  compiler takes SBML text). `crates/sbml` is the SBML level 3 version 2
  document the conversion writes (unit definitions, parameters, initial
  assignments, rules; a CellML model has no reactions) and its XML, which
  it writes itself: no libsbml in the workspace. `crates/convert` is the
  conversion of a CellML model (`mappings` of a conversion is the SBML
  element of every CellML element with an id, `Mapping`/`Kind`: the model,
  a unit definition or the parameter of the equivalence set of a variable,
  which the python package applies the metadata of the document to):
  `Ids` is one parameter per equivalence set
  (`assign`, after the analysis: the name of the variable the equation of
  the quantity is written next to, else one with an initial value, else
  the first, which is the variable the analyser of libcellml takes, so
  both converters give a quantity the same id; the component as a prefix
  on a clash),
  `units` expands the custom units to the base units of SBML as
  `units.py` does, `analysis` reads what the equations determine where the
  python converter asks the analyser of libcellml (a `Candidate` per side
  of an equation, the rate of a state or the value of a variable, matched
  to the equations which can determine one only first, so `J = dx/dt`
  next to `dx/dt = f` determines `J`; an equation which no candidate is
  left for, one whose right hand side uses its own target and a cycle of
  them are algebraic rules, `cyclic`), and `math` writes the mathematics
  with the ids of the quantities, the time of SBML for the variable of
  integration, `rateOf` for a derivative inside an expression and no
  degree on a square root. An operator SBML does not have, units the
  model does not define, an imported component, imported units and rate
  equations which give each other's rate (cellml/libcellml#1531) are
  refused. `scripts/cellml2sbml_parity.py` compares the SBML of
  `cellml-convert` with the SBML of the python converter over the corpus
  (local only, as the other corpus checks) and validates it with libsbml.
  The resets of a model become the events of SBML (`events.rs`: `groups`
  gathers the resets of one component, test variable and test value, which
  become one event with one assignment per reset in the order of their
  `order`, and `name` gives the event the id of the SBML event its trigger
  variable was written from; the trigger is the equality of the test
  variable and the test value, or the condition of a test variable which is
  `piecewise(1, condition, 0)` as the conversion of an SBML event writes
  it; the priority is the negated order, a variable which only a reset
  writes is no constant and neither is one computed from it, whose equation
  becomes an assignment rule and no initial assignment, since it changes
  whenever the reset fires (`analysis.rs`, `targets`); `mappings` gives the
  event of a group under the id of its test variable (`Kind::Event`), which
  the python package applies the delay, the priority and the flags of the
  metadata to).
  `crates/tocellml` is the conversion of an SBML model to CellML, the
  counterpart of `crates/convert` (issue #82, the stages of its plan): the
  SBML document is read by `sbmlsim-sbml` of sbmlsim-core, the crate of
  crates.io which reads every level and version of SBML core into the model
  of level 3,
  so the conversion never sees a level, and the CellML model it builds is
  written by `crates/cellml`. `math.rs` writes a
  formula of SBML as the mathematics of CellML (both are content MathML, so
  an operator keeps its element): every number carries the CellML name of
  its units and `dimensionless` when it has none, an infinity and a NaN
  become the elements of MathML, the time symbol becomes the variable of
  integration and avogadro the number SBML defines for it, `quotient(a, b)`
  becomes the truncation of `a / b` towards zero and `implies(a, b)`
  `not a or b`, a relation of
  more than two arguments the conjunction of its pairs and an n-ary
  operator of less than two arguments its value (`max(a)` is `a` as well,
  which libcellml needs); `Functions` expands the
  calls of the function definitions (a definition in a cycle of calls, a
  call of the wrong arity and one of a function the model does not define
  are refused), the factorial of a constant becomes its value
  (`eval::constant`, which evaluates a formula of numbers and operators
  alone) and a `delay`, a `factorial` of a variable and a `rateOf` which
  the conversion did not replace have no counterpart (`MathError`, as in
  `mathml.py`, so both engines refuse the same formulas). `units.rs` is the port of `cellmlunits.py`
  (`Units`: every unit definition as CellML units, a scale and a multiplier
  which is a power of ten as the prefix, any other multiplier as its power,
  `item` as new base units and `avogadro` as the dimensionless units of its
  value; the units of a compartment, a parameter, a species, an amount and
  the rate of a reaction, with the unit definition of the model which is
  identical to a quotient instead of new `a_per_b` units; the built in units
  of level 1 and 2, which the reader defines for every such model, are the
  kinds they stand for and no units of the CellML model, and `is_annotated`
  does not count them, so a model without units of its own is no incomplete
  annotation; a quotient takes a unit definition of the model which means
  the same units, where the python converter asks libsbml for a definition
  which also writes them the same way, so the two name such units
  differently and `identical` says why), `ids.rs` the names of CellML
  (`sanitize_name`, `unique_name`). `model.rs` is the model the conversion
  builds, the port of the structure of `sbml2cellml.py`: one component
  `sbml` with one variable per compartment, parameter and species, the
  local parameters of a kinetic law as `<reaction>_<parameter>`, a variable
  per reaction with its rate and per species reference with an id, the
  assignment rules as equations and the rate rules and the reaction terms
  of a species as differential equations, a concentration species in a
  compartment which changes in time with its `<species>_amount`, `time` as
  the variable of integration (`time_state` for a model which uses time
  without a differential equation, no `time` at all for an algebraic
  model), `Formulas` with the formulas of the model and the expansion of
  `rateOf`, and `variable_units` which gives the variables their units
  when the annotation of the model is complete. `eval.rs` is the evaluation of the
  formulas at the start, which CellML needs as numbers (`Start`: the value
  of a quantity is the value of its initial assignment, else of its
  assignment rule, else the value the model states, where a reaction is its
  rate and a species the quantity a formula means, the concentration unless
  it has only substance units; the evaluation is the one of the simulator of
  SBML, a value which is no boolean is true when it is not zero and the
  integer division truncates towards zero as the OpenMath dictionary of the
  MathML of SBML defines it, where libsbml takes only 1 as true and divides
  with a floor). `evaluate` of `model.rs` gives every initial assignment the
  value of its quantity and every compartment its size at the start, which
  converts the initial values of its species; an initial assignment which
  cannot be evaluated (a delay, a value which needs itself) is not
  converted, with a warning, as in the python converter. `events.rs` converts the events of
  the model to the resets of the component (`collect`: one `Event` per event
  which becomes resets, with the variable `<event>_trigger` of the condition
  and the formula of every assignment; `trigger_equation` is
  `piecewise(1, condition, 0)`, `add_resets` of `model.rs` one reset per
  assignment which fires when the trigger variable reaches 1, ordered by the
  priority of the event, where the assignment of a species with an
  `_amount` variable sets the amount; an event with a delay becomes a reset
  which fires when the trigger holds, with a warning, since the metadata of
  the conversion keeps the delay; an event without a trigger or an
  assignment and one whose formulas
  use a factorial, a delay or a `rateOf` is not converted, with a warning,
  as in the python converter). `algebraic.rs` converts the algebraic rules
  of the model to the implicit equations `0 = formula` of CellML, which name
  no variable where libcellml needs to know which one the equation
  determines: `match_rules` gives every rule a variable of its formula which
  nothing else determines (a compartment, parameter, species or species
  reference which is not constant, no target of another rule and no species
  a reaction changes), with a maximum matching when several rules share
  their candidates, and orders a rule after the rules which determine the
  other unknowns it uses; `solve` solves the rules at the start with the
  secant method, which is the guess of the solver and the size of a
  compartment an algebraic rule determines, and
  `add_constants_of_algebraic_rules` of `model.rs` states the other
  variables of a rule as the equations `y = value`, since libcellml takes
  any variable with an initial value in an implicit equation for its
  unknown. A model which needs a package is refused (`ConvertError`), and a
  formula with a delay has no counterpart in CellML;
  `scripts/sbml2cellml_parity.py`
  compares what both converters write over the examples, the SBML test
  suite and the BioModels cache (local only, as the other corpus checks).
  `warn_about_not` of `model.rs` warns about every equation whose formula
  holds a `not` of something which is no variable and no number, as
  `mathml.miscompiled_not` does on the python side.
  `origins` of a conversion is the SBML element of every element of the
  CellML model which stands for one (`Origin`, `Kind`: the model, a
  compartment, a species, a parameter, a reaction, a species reference, a
  local parameter, a unit definition or an event, under the variable of its
  trigger, in the order the python converter
  collects them), which the python package turns into the metadata of the
  conversion.
  `crates/python` is the module `sbml2cellml._rust` (pyo3, `abi3-py312`,
  no default member of the workspace: a test binary would have to link
  libpython) with both conversions, `convert_cellml_to_sbml` (with the
  mappings of the conversion) and `convert_sbml_to_cellml` (with its
  origins). `crates/cellml` is the reader of CellML 2.0,
  1.1 and 1.0 (`read` gives a `Document` with the version and the `Model`:
  unit definitions, components with their variables and their MathML
  (`math::Node`), connections, encapsulation and imports; a document of
  CellML 1.0 is read with its `public_interface` and its groups and gives
  the same model as the 2.0 document of the same system, the renamed built
  in units `meter` and `liter` included; an imported component is a
  component without a content and with an `ImportRef`, as libcellml reads
  it; `equivalence_sets` is the union of the connections). It validates
  nothing, resolves no import, does no file system and no network access
  and builds for `wasm32-unknown-unknown`. `Model::to_xml` of the same
  crate writes a model as a CellML 2.0 document (`write.rs`), whatever
  version it was read from, which the conversion of an SBML model writes
  as well: the interfaces of CellML 1.0 become the `interface` of a
  variable, a unit definition of a component becomes one of the model,
  new base units become a `<units>` without a `<unit>`, the offset of a
  unit is dropped, a number carries `dimensionless` when it has no units
  and one which needs an exponent is written in the `e-notation` of
  MathML (`<cn type="e-notation">1.5<sep/>-7</cn>`, the text `1.5e-7` is
  no number of CellML), an infinity and a NaN as the elements of MathML,
  and the metadata of the document (`cmeta:id`, RDF) is not written, as
  CellML 2.0 has no place for it. `crates/cli` is `cellml-info`,
  which prints what the reader reads as JSON,
  `cellml-convert`, which writes the SBML of a document,
  `cellml-write`, which writes the document again as CellML 2.0, and
  `sbml-convert`, which writes the CellML of an SBML model;
  `scripts/cellml_parity.py` compares what the reader reads with
  libcellml over the models of the Physiome selection and
  `scripts/cellml_write_parity.py` validates what the writer writes with
  libcellml and compares what libcellml reads of it with what it reads of
  the original (local only, as the other corpus checks). `crates/wasm` is the module of the online
  converter of the landing page, both conversions, built for
  `wasm32-unknown-unknown` with
  the cargo profile `wasm` (small, `panic = "abort"`): the interface is
  the C ABI of `allocate`, `convert_cellml_to_sbml`,
  `convert_sbml_to_cellml` (with the name the CellML model takes when the
  SBML model has no id) and `deallocate`,
  every string crosses it as the bytes of its UTF-8 in the memory of the
  module, and a conversion gives the JSON `{"sbml": ..., "warnings":
  [...]}`, `{"cellml": ..., "warnings": [...]}` or `{"error": ...}` (a
  CellML document with an import is refused, the module resolves none, and
  an SBML model which needs a package as well).
  `crates/wasm/tests/interface.rs` drives that ABI
  on the host, as the page does. `scripts/build_wasm.py` builds the
  module and copies it to the gitignored
  `docs/converter/sbml2cellml.wasm`, which the `documentation` workflow
  does before the site is built; `docs/javascripts/wasm.js` loads the
  module once per page and converts with it
  (`window.sbml2cellmlWasm`, which the online converter and the online
  simulator share); `docs/javascripts/converter.js` is the
  page (the tabs of the two directions and one `Panel` per direction with
  its own file, drop zone, example, status, result with its warnings,
  download and clipboard; the module is fetched once for both;
  `extra_javascript`
  of `zensical.toml`, the styles in `docs/stylesheets/extra.css`, the
  markup in `docs/index.md`, the example models in `docs/roundtrip/`).
  Without the module the converter says that
  it is not available and the rest of the page works.
  `docs/javascripts/simulate.js` simulates both sides of a conversion in the
  same page (issue #68): the panel of a direction gives its `Simulator` the
  two documents it holds (the file and the model the conversion wrote),
  libopencor runs the CellML one and sbmlsim-core the SBML one, and the two
  results are drawn as two plots of the same axes with one legend, with the
  largest difference between them below (`largestDifference`). The modules
  of npm `@opencor/libopencor` and `sbmlsim-core` are loaded from a CDN when
  the visitor simulates the first model, pinned to the versions of
  `docs/roundtrip/simulation/versions.json` which
  `scripts/build_simulation.py` writes, and the compiler of sbmlsim-core
  (`createCompiler` of `sbmlsim-core/compile`, `compiler.wasm` of
  sbmlsim-core 0.23.0 and newer, written next to the engine and the math
  library by the same script) compiles the SBML document in the browser; a
  release without it leaves the SBML side out, with a line in the status.
  The states of the CellML result are the series (`SERIES`, the first
  eight, the labels of the axes with the units of the model, the name of a
  state with its component when another state has that name as well), which
  `selectionOf` maps to the selections of sbmlsim-core (the concentration
  `[species]` unless the variable is an amount, `<species>_amount` the
  amount of the species), so both plots hold the same quantities; an item of
  the legend shows or hides its series in both plots, and the axes follow
  the series which are shown. Both simulations use the solver settings of
  the python package and scale the absolute tolerance with the smallest
  initial value of a state (`smallest`), which a model of a small
  compartment needs: the states of sbmlsim-core are amounts, which are far
  below the tolerance otherwise, and both simulators are run once more with
  the scaled tolerance, as the python packages do.
  `docs/javascripts/simulator.js` is the online simulator of the landing
  page, the section below the online converter: a published model of
  `docs/simulator/models.json` is converted in the browser (`wasm.js`) and
  both sides of the conversion are simulated next to each other, libopencor
  the CellML side and sbmlsim-core the SBML side, with one set of sliders
  for the parameters of both (`Cellml` and `Sbml` keep the document and the
  compiled model of every model the visitor opens, so a slider runs the two
  simulations again without a conversion or a compilation; every model is
  read under its own URL, since libopencor keeps a file by its URL; a
  generation counter drops the model which the visitor left while it was
  built). `scripts/build_simulator_models.py` writes the selection and the
  model files of `docs/simulator/`, which are committed since the caches of
  the two checks are local: `CHOICES` is the curated selection (the first
  one is the model the page opens with, the repressilator), and the script
  takes the first six parameters of a model a slider can set (constant,
  with a value and determined by nothing else), the first eight states as
  the series of the plots and, for every one of them, the id of the SBML
  parameter, the component and the variable of CellML and the selection of
  sbmlsim-core, so the page needs no analysis of its own; it refuses a
  model which does not pass every stage of its check, which the conversion
  refuses, whose two simulations differ by more than the tolerance of the
  checks, at the published values and with every slider moved, or whose
  sliders do not change the simulation. `tests/test_simulator_models.py`
  checks the committed manifest against the models and the two converters.
  `docs/javascripts/repressilator.js` is the interactive simulation of the
  roundtrip page (issue #101), which is its first section and loads the two
  simulators when the page opens (`Simulation.load`, a `Try again` button
  when the load fails): the sliders of five parameters of the
  repressilator (`PARAMETERS`, the values of the published model, which
  `tests/test_package.py` checks against `docs/roundtrip/repressilator.xml`)
  drive both simulations, `Cellml` simulates the CellML model of the page
  with libopencor (`SedChangeAttribute` per parameter, the module of npm
  `@opencor/libopencor` from a CDN, which runs without cross-origin
  isolation as long as the simulation is not run in a background thread),
  `Sbml` the SBML model of the page with sbmlsim-core, which it compiles in
  the browser (`preinit` per parameter, the hosts `compile.mjs` and
  `loader.mjs` of npm `sbmlsim-core` from a CDN, the compiler, the engine
  and the math library from the page, so nothing is compiled ahead of time); `docs/javascripts/chart.js` is the chart of
  both pages (`window.sbml2cellmlChart`: `Chart` draws a timecourse on a
  canvas in the colors of the theme and every chart again when the visitor
  switches the palette, with `themeColor`, `niceStep` and the `COLORS` of
  the series). `scripts/build_simulation.py` writes the three modules of
  sbmlsim-core the python package embeds (`runtime_wasm`: the compiler, the
  engine and the math library) and the versions of the two packages into
  the gitignored `docs/roundtrip/simulation/`, which the `documentation`
  workflow does as well; without the assets the pages say that the
  simulation is not available.
- `console.py`, `log.py`: rich console for scripts and the CLI, opt-in rich
  logging. Library code logs with `logging.getLogger(__name__)` and lazy `%s`
  formatting (ruff `G`), it never prints.
- `testsuite/`: `sbml2cellml-testsuite run|report` runs the SBML test suite
  through both converters and both simulators. `cases.py` fetches
  `cases/semantic` of the pinned `SUITE_COMMIT` of the suite repository into
  the cache (partial, one commit deep `git` clone, `_git`) and reads
  the cases (`PACKAGE_PREFIXES` skips a case which needs a package the
  converters do not support; `comp` is not among them, its submodels are
  flattened); `compare.py` checks a simulation against the expected results
  (`|value - expected| <= absolute + relative * |expected|` with the
  tolerances of the settings of the case, not the tolerances of the solver;
  the time points are the first column of a result and of the expected
  results, `TIME_POINTS`, and every variable is taken by its name, so a
  model with a variable named `time` is compared, as far as the simulators
  return that variable: sbmlsim-core gives one column for the selection
  `time` and libopencor the parameter under its full name when the column
  of the time points is called `time`, so the cases 01820 and 01821 fail
  with `variable time missing in the result`);
  `runner.py`'s `SOLVER_SETTINGS` are the solver settings of every
  simulation (tolerances 1e-9/1e-12, 100000 internal steps between two time
  points; relaxed tolerances only when CVODE fails, `_simulate`);
  `simulators.py` has the sbmlsim-core and libopencor functions run
  inside `worker.py`'s `SimulatorWorker` processes (one process per
  simulator for the whole run, for the timeout and the isolation of a
  crash); `runner.py` is the five-stage pipeline
  (`sbmlsim`/`sbml2cellml`/`libopencor`/`cellml2sbml`/`roundtrip`) per
  case, a failed stage keeps the complete text of its exception
  (`error_message`)
  and the wall time of its simulation (`StageResult.seconds`, measured in
  the worker around the call of the simulator, the compilation of the model
  included); `results.py` is `SuiteResult` (JSON) with `regressions`/
  `improvements` and `seconds` per stage (the integration, and the setup of
  the simulator with `setup=True`) and the stages of the run
  (`SuiteResult.stages`, `STAGES` for an SBML first run and `CELLML_STAGES`
  for the Physiome check, `cellml_first`/`comparison_stage`); `report.py` renders
  `docs/testsuite.md` (the solver
  settings of the intro come from `SOLVER_SETTINGS`, `timing_lines` is the
  timing section of the two simulators, the failing cases are
  grouped by `_reason` and listed with their complete errors in fenced
  blocks, nothing is shortened or replaced; a numerical mismatch is
  grouped by what the tags of the case say about it: `DELAYED_EVENT` for a
  model which uses the delay symbol, whose event the conversion leaves
  out, `RESETS` for the CellML simulation of a model with events, which
  libopencor does not apply, and `MISMATCH` for the others); `figure.py` its
  bar diagram `docs/images/testsuite.svg` and `testsuite_dark.svg` (also in
  `README.md`) and the timings `testsuite_timings.svg` and
  `testsuite_timings_dark.svg` (libopencor against sbmlsim-core per case on
  logarithmic axes); `cli.py` is the
  `sbml2cellml-testsuite` entry point.
- `biomodels/` (run locally, never in CI; see `biomodels/README.md`):
  `sbml2cellml-biomodels run|update|report` runs the manually
  curated SBML models of BioModels through the same pipeline. `models.py`
  queries and downloads the models through the BioModels REST API, cached on
  disk, and reads/writes the selection `biomodels/models.json`; `cases.py`
  builds a case for a downloaded model with the generic timecourse (0 to 100
  time units, 100 steps; comparison tolerances `RELATIVE` 1e-3 and `ABSOLUTE`
  1e-6); `runner.py` turns a list of ids into cases (skipping
  a failed download or a model without variables) and calls
  `sbml2cellml.testsuite.runner.run_suite`, whose `sbmlsim` stage uses the
  sbmlsim-core simulation of the original model as the expected results since
  BioModels has none; `cli.py` is the `sbml2cellml-biomodels` entry point,
  which renders the report `docs/biomodels.md` with the report and figure
  code of the test suite.
- `physiome/` (run locally, never in CI; see `physiome/README.md`):
  `sbml2cellml-physiome run|update|report` runs curated CellML models of the
  Physiome Model Repository through the same stages in the order of a CellML
  model (`CELLML_STAGES`:
  `libopencor`/`cellml2sbml`/`sbmlsim`/`sbml2cellml`/`roundtrip`), the
  libopencor simulation of the published model as the expected results.
  `models.py` reads the exposures through the webservice of the repository
  (`Accept: application/vnd.physiome.pmr2.json.1`), which gives the title,
  the commit and the CellML file of an exposure, clones the workspace of an
  exposure at that commit into the cache (the repository refuses a shallow
  fetch, so `git init`/`fetch`/`checkout` of the whole workspace, which also
  gives a model the files it imports; `remove_tree` makes a read-only file
  writable before it removes it, since git marks its objects read-only and
  windows refuses to unlink them) and reads/writes the selection
  `physiome/models.json` (one exposure per workspace, the first 100 by id);
  `cases.py` builds the case with the generic timecourse (0 to 100 time
  units, 1000 steps: the models are stiff and switch their right-hand side
  hard, where the two solvers step over the switch differently on a coarse
  output grid; tolerances `RELATIVE` 1e-3 and `ABSOLUTE` 1e-6) and the
  map `PhysiomeCase.columns` from the names of the libopencor result
  (`component/variable` and, for a name no other variable of the model has,
  the name alone, as `simulate._result_names` writes them; the variable of
  integration maps to `time`) to the SBML ids of `VariableIds`, so both
  sides of a comparison hold the same columns; `runner.py` is the pipeline
  (`prepare_cases` skips a model which cannot be cloned, read or analysed
  with the kind of its problem, `skip_reason`/`SKIP_REASONS`, and logs the
  complete error, since the report groups the skipped models by reason;
  `run_case` compares the SBML side against the renamed libopencor result);
  `cli.py` is the `sbml2cellml-physiome` entry point, which renders
  `docs/physiome.md` with the report and figure code of the test suite.
- `overview/` (no simulation, rendered from the committed results of the
  three checks): `sbml2cellml-overview` writes the two pages across them.
  `checks.py` holds the `Check` of every check (its title, its page, its
  results file, what a case of it is and the url of a model), `load_runs`
  reads the results files (a missing one is logged and left out) and
  `works` whether every stage of a case passes; `ROLES` names what the
  stages do, which is the same for a check whose source is the SBML model
  and one whose source is the CellML model. `figure.py` renders the
  wall time of libopencor against the one of sbmlsim-core over every check
  (one color and one marker per check) for every phase of `PHASES` (the
  setup of the simulator, the integration, the two together) and the
  median of the three phases per check; `report.py` renders
  `docs/benchmarks.md` (one section per phase, from `setup_pairs`,
  `timing_pairs` and `total_pairs` of the test suite figures) and `docs/models.md` (every model of BioModels and of the
  Physiome Model Repository with the status of its stages and whether it
  works, and the models which do not run with their reason); `cli.py` is
  the `sbml2cellml-overview` entry point. `tests/test_overview.py` renders
  both pages from the committed results files and fails when they differ
  from the committed pages, so a check which ran without the overview being
  rerun is caught by the unit tests.

## Conventions

- ty with `error-on-warning = true`: zero diagnostics, rule specific
  `# ty: ignore[rule-name]` only.
- Full type annotations and google-style docstrings on every module, class and
  function (ruff `D`; `examples/` and `tests/` exempt).
- `examples/` at the top level holds the runnable examples and
  `examples/models/` the glimepiride SBML models, `repressilator.xml`
  (BIOMD0000000012) and `test_model.cellml`; the
  tests read the models via `MODELS_DIR` in `tests/conftest.py`.
  `examples/repressilator_example.py --docs` writes the models, the table and
  the figures of the documentation page `docs/roundtrip.md`
  (`docs/roundtrip/`, `docs/images/repressilator*.svg`, included with
  `pymdownx.snippets`; the SBML model and the CellML model of
  `docs/roundtrip/` are the examples of the online converter);
  `tests/test_examples.py` fails when
  the documented models differ from the ones the example writes. Generated
  CellML goes to the gitignored `examples/results/`. Small fixtures created
  for a test go to `tests/data/`.
- Known conversion issues are documented in `docs/conversion-issues.md` and encoded in the
  tests (`delay_model` in `tests/test_sbml2cellml.py`, the kidney model in
  `tests/test_simulate.py`); fixing a gap means removing its test, not
  weakening the assertion.
- No em dash in any text, use `-`.
- Release notes go in `docs/release-notes/x.y.z.md` as part of a release
  commit, the logo below the heading, with an entry in the nav of
  `zensical.toml` and in the overview `docs/release-notes/index.md`
  (`tests/test_package.py` checks all three); the release workflow uses the
  file as body of the GitHub release.
- The logo is `docs/images/sbml2cellml-logo.png`, referenced by its absolute
  URL on `develop` in the README and the release notes; the favicon set
  (`favicon.svg`, also the header logo, `favicon.ico`, `apple-touch-icon.png`)
  is in `docs/images/favicon/`, linked in `overrides/main.html`.
- `references/` holds the CellML specification and libopencor notes, it is not
  part of the documentation site.
- Test models built with libcellml live in `tests/cellml_models.py`;
  `tests/data/` holds the import fixtures.
- the roundtrip tests simulate the SBML side with sbmlsim-core
  (`tests/simulators.py`) and the CellML side with libopencor, both in the
  process of the test.
- `testsuite/results.json`, `docs/testsuite.md` and `docs/images/testsuite*.svg`
  (the bar diagram and the timings) are generated by `sbml2cellml-testsuite
  run` (or `report`) and committed;
  the full-suite test (`tests/test_testsuite_full.py`) fails on regressions
  against them; accept improvements by regenerating them.
- `biomodels/models.json`, `biomodels/results.json`, `docs/biomodels.md` and
  `docs/images/biomodels*.svg` are generated (`update` and `run`) and
  committed. The check runs locally only, there is no workflow and no gating
  test for it: rerun it after converter changes, review the regressions it
  prints and commit the regenerated files. The same holds for
  `physiome/models.json`, `physiome/results.json`, `docs/physiome.md` and
  `docs/images/physiome*.svg`.
- `docs/models.md`, `docs/benchmarks.md` and `docs/images/benchmarks*.svg`
  are rendered from the three results files by `sbml2cellml-overview` and
  committed; rerun the command whenever a check wrote new results, the unit
  tests fail while they are stale.
