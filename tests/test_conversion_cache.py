"""Content identity, isolation and eviction of cached conversions."""

from pathlib import Path

import pytest

from sbml2cellml import cellml, rust
from sbml2cellml._cache import ModelCache
from sbml2cellml.cellml2sbml import convert_cellml2sbml
from sbml2cellml.sbml2cellml import convert_sbml2cellml
from tests.conftest import DATA_DIR
from tests.sbml_models import annotated_species, event_model, simple_model, write_sbml


def _pad(path: Path) -> None:
    """Exercise the size threshold without a large model fixture."""
    with path.open("a", encoding="utf-8") as stream:
        stream.write(" " * 65536)


def test_lru() -> None:
    cache: ModelCache[int, int] = ModelCache()
    for i in range(4):
        cache.put(i, i)
    assert cache.get(0) == 0
    cache.put(4, 4)
    assert cache.get(1) is None
    assert cache.get(0) == 0


def test_repeated_forward_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hit returns a fresh model and rewrites RDF with the new subject."""
    source = event_model("cached_events")
    annotated_species(source)
    path = write_sbml(tmp_path / "source.xml", source)
    _pad(path)
    first, second = tmp_path / "a.cellml", tmp_path / "b.cellml"
    model = convert_sbml2cellml(path, first)
    model.component(0).variable("S1").setName("modified")
    with monkeypatch.context() as patch:
        patch.setattr(cellml, "validate_model", lambda _: pytest.fail("analysed twice"))
        cached = convert_sbml2cellml(path, second)
    assert cached.component(0).variable("S1").id() == "S1"
    assert cached.component(0).reset(0).testVariable().name() == "e1_trigger"
    assert second.read_bytes() == first.read_bytes()
    assert second.with_suffix(".rdf").read_bytes() == first.with_suffix(
        ".rdf"
    ).read_bytes().replace(b"a.cellml#", b"b.cellml#")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("cached_events", "edited_events"), encoding="utf-8")
    assert convert_sbml2cellml(path, second).name() == "edited_events"


def test_repeated_reverse_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RDF changes take effect even if the CellML and its path stay fixed."""
    source = simple_model("cached_metadata")
    annotated_species(source)
    path = tmp_path / "a.cellml"
    convert_sbml2cellml(write_sbml(tmp_path / "a.xml", source), path)
    _pad(path)
    first = convert_cellml2sbml(path)
    first.getModel().getParameter("S1").setName("modified")
    with monkeypatch.context() as patch:
        patch.setattr(
            rust, "convert_cellml_to_sbml", lambda _: pytest.fail("converted twice")
        )
        second = convert_cellml2sbml(path, tmp_path / "b.xml")
    assert second.getModel().getParameter("S1").getName() == "glucose & co"
    assert (tmp_path / "b.xml").is_file()
    rdf = path.with_suffix(".rdf")
    rdf.write_text(
        rdf.read_text(encoding="utf-8").replace("glucose", "fructose"), encoding="utf-8"
    )
    edited = convert_cellml2sbml(path)
    assert edited.getModel().getParameter("S1").getName() == "fructose & co"


def test_import_updates_are_not_cached(tmp_path: Path) -> None:
    parent, child = tmp_path / "parent.cellml", tmp_path / "import_child.cellml"
    parent.write_bytes((DATA_DIR / "import_parent.cellml").read_bytes())
    _pad(parent)
    text = (DATA_DIR / "import_child.cellml").read_text(encoding="utf-8")
    for value in ("0.1", "0.2"):
        child.write_text(
            text.replace('initial_value="0.1"', f'initial_value="{value}"'),
            encoding="utf-8",
        )
        doc = convert_cellml2sbml(parent)
        assert doc.getModel().getParameter("k").getValue() == float(value)


def test_bypass_repeats_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unchecked conversion cannot satisfy a later checked request."""
    path = write_sbml(tmp_path / "uncached.xml", simple_model("uncached"))
    _pad(path)
    original = cellml.validate_model
    calls = []

    def validate(model):
        calls.append(model.name())
        return original(model)

    monkeypatch.setattr(cellml, "validate_model", validate)
    convert_sbml2cellml(path, validate=False)
    convert_sbml2cellml(path)
    convert_sbml2cellml(path)
    convert_sbml2cellml(path, cache=False)
    assert calls == ["uncached", "uncached"]
