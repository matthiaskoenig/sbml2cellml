"""Tests of the package metadata and the test fixtures."""

import importlib.metadata
import logging
import re
import subprocess
import sys
from pathlib import Path

import libsbml

import sbml2cellml
from sbml2cellml import log
from tests.conftest import GLIMEPIRIDE_MODELS, MODELS_DIR, TEST_MODEL_PATH

ROOT = Path(__file__).parent.parent
# the README and the release notes are also shown on GitHub and PyPI, so the
# logo is referenced by its absolute URL
LOGO = (
    '<img alt="sbml2cellml logo" src="https://raw.githubusercontent.com/'
    'matthiaskoenig/sbml2cellml/develop/docs/images/sbml2cellml-logo.png" width="150">'
)


def test_version_is_consistent() -> None:
    """The module, the installed metadata and the citation agree on the version.

    `bump-my-version` updates the module and `CITATION.cff`; the metadata of the
    editable install follows through the `cache-keys` of `[tool.uv]`.
    """
    version = sbml2cellml.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert importlib.metadata.version("sbml2cellml") == version
    assert f'version: "{version}"' in (ROOT / "CITATION.cff").read_text()


def test_release_notes_are_in_the_documentation() -> None:
    """Every release has its notes, in the navigation and in the overview.

    The notes of the current version exist before it is bumped, so a release
    cannot be made without them.
    """
    notes_dir = ROOT / "docs" / "release-notes"
    versions = {path.stem for path in notes_dir.glob("*.md")} - {"index"}
    assert sbml2cellml.__version__ in versions
    nav = (ROOT / "zensical.toml").read_text()
    overview = (notes_dir / "index.md").read_text()
    for version in versions:
        assert f'{{ "{version}" = "release-notes/{version}.md" }}' in nav, version
        assert f"| [{version}]({version}.md) |" in overview, version


def test_logo_is_in_the_readme_and_the_release_notes() -> None:
    """The README and the notes of every release start with the logo."""
    assert (ROOT / "docs" / "images" / "sbml2cellml-logo.png").is_file()
    assert (ROOT / "README.md").read_text().startswith(f"{LOGO}\n")
    for path in (ROOT / "docs" / "release-notes").glob("*.md"):
        if path.stem != "index":
            heading, logo = path.read_text().splitlines()[:2]
            assert heading == f"# Release notes for sbml2cellml {path.stem}", path
            assert logo == LOGO, path


def test_models_exist() -> None:
    assert TEST_MODEL_PATH.is_file()
    for name in GLIMEPIRIDE_MODELS:
        assert (MODELS_DIR / f"{name}.xml").is_file(), name


def test_package_logger_has_null_handler() -> None:
    handlers = logging.getLogger("sbml2cellml").handlers
    assert any(isinstance(h, logging.NullHandler) for h in handlers)


def test_enable_rich_logging_is_idempotent() -> None:
    logger = log.enable_rich_logging()
    log.enable_rich_logging()
    rich_handlers = [h for h in logger.handlers if type(h).__name__ == "RichHandler"]
    assert len(rich_handlers) == 1


def test_the_sliders_of_the_page_set_parameters_of_the_model() -> None:
    """The sliders of `docs/roundtrip.md` are parameters of the SBML model.

    The interactive simulation of the page sets the parameters of both
    models, so every slider has to be a constant parameter of the model
    (a parameter a rule determines cannot be set) and start at the value
    the published model has.
    """
    script = (ROOT / "docs" / "javascripts" / "repressilator.js").read_text(
        encoding="utf-8"
    )
    sliders = {
        match.group("id"): float(match.group("value"))
        for match in re.finditer(
            r'id: "(?P<id>\w+)",\s*\n\s*label: [^\n]*\n\s*unit: [^\n]*\n'
            r"\s*value: (?P<value>[\d.]+),",
            script,
        )
    }
    assert sliders, "the script has no sliders"
    document = libsbml.readSBMLFromFile(
        str(MODELS_DIR.parent.parent / "docs" / "roundtrip" / "repressilator.xml")
    )
    model = document.getModel()
    ruled = {rule.getVariable() for rule in model.getListOfRules()}
    for sid, value in sliders.items():
        parameter = model.getParameter(sid)
        assert parameter is not None, f"the model has no parameter {sid}"
        assert parameter.getConstant(), f"{sid} is not a constant of the model"
        assert sid not in ruled, f"a rule determines {sid}"
        assert parameter.getValue() == value, f"{sid} starts at {parameter.getValue()}"


def test_the_scripts_of_the_pages_are_loaded_in_the_order_they_need() -> None:
    """Every script of `docs/javascripts/` is loaded, the chart first.

    `chart.js` holds the chart and the helpers of the theme, which
    `simulate.js` and `repressilator.js` take from `window.sbml2cellmlChart`
    when they are evaluated, so it has to come first in `extra_javascript`.
    """
    scripts = [
        f"javascripts/{path.name}"
        for path in sorted((ROOT / "docs" / "javascripts").iterdir())
        if path.suffix == ".js"
    ]
    configuration = (ROOT / "zensical.toml").read_text(encoding="utf-8")
    loaded = re.findall(r'"(javascripts/[\w.-]+\.js)"', configuration)
    assert sorted(loaded) == scripts, "a script of the documentation is not loaded"
    assert loaded[0] == "javascripts/chart.js", "the chart is loaded after its users"


def test_the_panels_of_the_converter_have_a_simulation() -> None:
    """Both directions of the online converter simulate both models.

    `docs/javascripts/simulate.js` gives every panel of the converter a
    `Simulator`, which needs the markup of the simulation in the page: the
    button, the end and the steps of the timecourse, the status, the legend,
    the canvas of the CellML plot and of the SBML plot and the line of the
    difference between the two results.
    """
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    # the online simulator of the page below the converter has markup of
    # its own, which this test is not about
    page, _, simulator = index.partition("## Online simulator")
    assert simulator, "the page has no online simulator"
    for direction in ("cellml2sbml", "sbml2cellml"):
        assert f'data-panel="{direction}"' in page, f"no panel of {direction}"
    roles = (
        'data-role="simulation"',
        'data-action="simulate"',
        'data-role="end"',
        'data-role="steps"',
        'data-role="simulation-status"',
        'data-role="plots"',
        'data-role="plot-cellml"',
        'data-role="plot-sbml"',
        'data-role="difference"',
        'data-role="legend"',
    )
    for role in roles:
        assert page.count(role) == 2, f"{role} is not in both panels"
    assert page.count("<canvas></canvas>") == 4, "every panel plots both sides"


def test_the_rust_converters_import_neither_libsbml_nor_libcellml() -> None:
    """`sbml2cellml.rust` converts without libsbml and libcellml, so it does not import them.

    The wheels of libcellml link `libxml2.so.2`, which ubuntu 26.04 does not
    ship; the package imports its conversions when they are first used.
    """
    sbml = (
        '<sbml xmlns="http://www.sbml.org/sbml/level3/version2/core" level="3" '
        'version="2"><model id="m"><listOfParameters><parameter id="k" value="1" '
        'constant="true"/></listOfParameters></model></sbml>'
    )
    code = (
        "import sys\n"
        "from sbml2cellml import rust\n"
        "cellml, warnings, origins = rust.convert_sbml_to_cellml(sys.argv[1], 'm')\n"
        "assert '<model' in cellml\n"
        "print(sorted(m for m in ('libsbml', 'libcellml') if m in sys.modules))\n"
    )
    found = subprocess.run(
        [sys.executable, "-c", code, sbml],
        capture_output=True,
        text=True,
        check=True,
    )
    assert found.stdout.strip() == "[]"
    # the conversions are the ones of their modules
    from sbml2cellml.sbml2cellml import convert_sbml2cellml

    assert sbml2cellml.convert_sbml2cellml is convert_sbml2cellml
