# Release notes

The releases of `sbml2cellml`, newest first. Every release is available from [pypi](https://pypi.org/project/sbml2cellml/#history) and as [GitHub release](https://github.com/matthiaskoenig/sbml2cellml/releases).

## Unreleased

- SBML simulations use the `native-c` backend of sbmlsim-core. The first run needs a C compiler and caches the compiled model for reuse. New simulation reports include the backend.
- Simulation workers transfer numeric arrays. The OpenCOR adapter reads only requested columns and skips unused units. Both adapters report Python result collection in `timings["collect"]`.
- SBML to CellML uses the validation performed by the libCellML analyser. CellML to SBML avoids repeated file reads and skips the import probe for flat models without the word `import`. Both directions avoid unused metadata lookups.
- [Conversion boxplots](../benchmarks.md#conversion-times) show both directions by model collection alongside the histograms.

## Published

| version | date | content |
| --- | --- | --- |
| [0.7.0](0.7.0.md) | 2026-12-17 | Conversion time histograms, refreshed benchmarks and Python 3.12 through 3.15 |
| [0.6.3](0.6.3.md) | 2026-12-13 | the simulation of the SBML models with sbmlsim-core 0.87.0, which carries only permissive third-party code, and the SBML reader sbmlsim-sbml 0.87.0 of the rust converters |
| [0.6.2](0.6.2.md) | 2026-12-04 | the rust converters without libsbml and libcellml, which ubuntu 26.04 cannot load |
| [0.6.1](0.6.1.md) | 2026-12-02 | 4 GiB of memory for the WebAssembly module of the online converter and simulator |
| [0.6.0](0.6.0.md) | 2026-11-24 | both conversions in rust and in the browser, the online converter and the online simulator of the documentation, events through the roundtrip, hierarchical models, the Physiome check and the model overview |
| [0.5.0](0.5.0.md) | 2026-11-22 | the SBML models are simulated with sbmlsim-core instead of roadrunner, the cases from a pinned commit of the test suite, timing benchmarks of both simulators, libcellml 0.7.2 with Windows support, python 3.14 |
| [0.4.3](0.4.3.md) | 2026-10-22 | certifi 2026.10.19 and uv 0.13.4 in the lock (GHSA-6q48-6c7w-9gw2, GHSA-hq85-5cpj-mr62), logo and favicon |
| [0.4.2](0.4.2.md) | 2026-09-28 | libopencor from PyPI in the `simulate` extra |
| [0.4.1](0.4.1.md) | 2026-09-19 | names, notes and annotations as RDF next to the CellML model and back, every reaction a variable of its rate |
| [0.4.0](0.4.0.md) | 2026-09-19 | amounts in changing compartments, formulas as ASTs, NaN initial assignments, roundtrip example, libsbml 5.21.2 |
| [0.3.5](0.3.5.md) | 2026-09-19 | complete errors and the tolerances in the reports of the SBML test suite and BioModels, stage `roadrunner` |
| [0.3.4](0.3.4.md) | 2026-09-19 | robust CVODE simulations: more solver steps, relaxed tolerances when the integrator fails |
| [0.3.3](0.3.3.md) | 2026-09-19 | BioModels results in the documentation, initial assignments of variables with a rate rule |
| [0.3.2](0.3.2.md) | 2026-09-19 | units in both directions, release notes in the documentation |
| [0.3.1](0.3.1.md) | 2026-09-19 | overview figure of the SBML test suite, algebraic rules, rateOf, conversion factors, documentation |
| [0.3.0](0.3.0.md) | 2026-09-19 | function definitions, initial assignments, local parameters, stoichiometries, time and avogadro, algebraic models |
| [0.2.0](0.2.0.md) | 2026-09-18 | libcellml 0.7 and python 3.14 |
| [0.1.0](0.1.0.md) | 2026-09-18 | first release: SBML to CellML, CellML to SBML, simulation, SBML test suite |
