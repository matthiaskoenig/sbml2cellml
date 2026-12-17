"""Tests of the suite results and the regression detection."""

import json
from pathlib import Path

from sbml2cellml.testsuite.results import (
    STAGES,
    CaseResult,
    StageResult,
    SuiteResult,
    improvements,
    regressions,
)


def suite(status_00001: str, message: str = "") -> SuiteResult:
    stages = {stage: StageResult("pass") for stage in STAGES}
    stages["roundtrip"] = StageResult(
        status_00001, message, 0.5 if status_00001 == "fail" else None
    )
    return SuiteResult(
        suite="3.5.0",
        version="0.1.0",
        cases={
            "00001": CaseResult(
                "00001", ["Amount"], ["Compartment", "Species"], stages
            ),
            "00002": CaseResult(
                "00002", [], [], {stage: StageResult("skip", "x") for stage in STAGES}
            ),
        },
        skipped={"00003": "package comp"},
    )


def test_json_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "results.json"
    original = suite("fail", "S1 exceeds the tolerance")
    original.versions = {"libcellml": "0.7.2"}
    original.cases["00001"].name = "Repressilator"
    original.to_json(path)
    text = path.read_text()
    assert text.startswith("{")
    assert '"00001"' in text and "timestamp" not in text
    loaded = SuiteResult.from_json(path)
    assert loaded == original
    assert loaded.cases["00001"].name == "Repressilator"
    original.to_json(path)
    assert path.read_text() == text  # deterministic


def test_from_json_without_name(tmp_path: Path) -> None:
    path = tmp_path / "results.json"
    original = suite("pass")
    original.to_json(path)
    data = json.loads(path.read_text())
    for case in data["cases"].values():
        case.pop("name", None)
    path.write_text(json.dumps(data))
    loaded = SuiteResult.from_json(path)
    assert loaded.cases["00001"].name == ""


def test_json_rounds_max_excess(tmp_path: Path) -> None:
    # a full-precision max_excess is an artifact of the solver and the
    # machine it ran on; rounding to 3 significant digits keeps the file
    # stable across machines instead of churning on every regeneration
    path = tmp_path / "results.json"
    original = suite("fail", "S1 exceeds the tolerance")
    original.cases["00001"].stages["roundtrip"].max_excess = 0.5
    original.to_json(path)
    loaded = SuiteResult.from_json(path)
    assert loaded.cases["00001"].stages["roundtrip"].max_excess == 0.5

    original.cases["00001"].stages["roundtrip"].max_excess = 0.009634334135793121
    original.to_json(path)
    loaded = SuiteResult.from_json(path)
    assert loaded.cases["00001"].stages["roundtrip"].max_excess == 0.00963


def test_counts() -> None:
    result = suite("fail")
    assert result.counts("roundtrip") == {"pass": 0, "fail": 1, "skip": 1}
    assert result.counts("sbmlsim") == {"pass": 1, "fail": 0, "skip": 1}


def test_regressions_and_improvements() -> None:
    old = suite("pass")
    new = suite("fail", "S1 exceeds the tolerance")
    assert regressions(old, new) == [
        "00001 roundtrip: pass -> fail (S1 exceeds the tolerance)"
    ]
    assert regressions(new, old) == []
    assert improvements(new, old) == ["00001 roundtrip: fail -> pass"]
    missing = suite("pass")
    del missing.cases["00002"]
    assert regressions(old, missing) == ["00002: missing"]


def test_regressions_and_improvements_ignore_a_stage_of_one_side_only() -> None:
    """A renamed stage (e.g. `roadrunner` to `sbmlsim`) has nothing to compare."""
    old = suite("pass")
    new = suite("fail", "S1 exceeds the tolerance")
    for case in old.cases.values():
        case.stages.pop("sbmlsim")
    assert regressions(old, new) == [
        "00001 roundtrip: pass -> fail (S1 exceeds the tolerance)"
    ]
    assert improvements(new, old) == ["00001 roundtrip: fail -> pass"]


def test_seconds_of_a_stage() -> None:
    result = SuiteResult(
        "3.5.0",
        "0.1.0",
        {
            "00001": CaseResult(
                "00001",
                [],
                [],
                {
                    "sbmlsim": StageResult("pass", seconds=0.5),
                    "libopencor": StageResult("fail", "x", seconds=1.5),
                },
            ),
            "00002": CaseResult(
                "00002",
                [],
                [],
                {
                    "sbmlsim": StageResult("pass", seconds=0.25),
                    "libopencor": StageResult("skip", "sbmlsim failed"),
                },
            ),
        },
    )
    assert result.seconds("sbmlsim") == {"00001": 0.5, "00002": 0.25}
    # a stage without a simulation has no time
    assert result.seconds("libopencor") == {"00001": 1.5}
    assert result.seconds("roundtrip") == {}


def test_json_rounds_the_seconds(tmp_path: Path) -> None:
    result = SuiteResult(
        "3.5.0",
        "0.1.0",
        {
            "00001": CaseResult(
                "00001", [], [], {"sbmlsim": StageResult("pass", seconds=0.123456789)}
            )
        },
    )
    path = tmp_path / "results.json"
    result.to_json(path)
    assert '"seconds": 0.123' in path.read_text(encoding="utf-8")
    assert SuiteResult.from_json(path).cases["00001"].stages["sbmlsim"].seconds == 0.123
