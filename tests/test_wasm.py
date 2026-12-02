"""The module of the online converter in Node, with a memory beyond 2 GiB."""

import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import build_wasm
from tests.conftest import MODELS_DIR

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = """
import {readFileSync} from "node:fs";
import {pathToFileURL} from "node:url";
const [wasmPath, loaderPath, modelPath] = process.argv.slice(2);
globalThis.window = {};
await import(pathToFileURL(loaderPath).href);
const bytes = readFileSync(wasmPath);
const {instance} = await WebAssembly.instantiate(bytes, {});
const memory = instance.exports.memory;
const PAGE = 65536;
const TWO_GIB = 2 ** 31;
// reserve the address space up to 2 GiB and a little more: the next growth of
// the allocator of the module then lands above 2^31
memory.grow(TWO_GIB / PAGE + 16 - memory.buffer.byteLength / PAGE);
const raw = instance.exports.allocate(4 * 1024 * 1024);
if (raw >= 0) throw new Error(`the buffer is below 2 GiB: ${raw}`);
instance.exports.deallocate(raw, 4 * 1024 * 1024);
const result = window.sbml2cellmlWasm.convert(
  instance, "cellml2sbml", readFileSync(modelPath, "utf8"), "m");
if (memory.buffer.byteLength <= TWO_GIB) throw new Error("memory is below 2 GiB");
console.log(JSON.stringify({sbml: result.sbml ?? null, error: result.error ?? null,
  pointer: raw >>> 0}));
"""


def test_module_converts_with_buffers_above_2_gib(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    build_wasm.build()
    script = tmp_path / "run.mjs"
    script.write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run(
        [
            node,
            str(script),
            str(build_wasm.MODULE),
            str(ROOT / "docs" / "javascripts" / "wasm.js"),
            str(MODELS_DIR / "test_model.cellml"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    import json

    out = json.loads(done.stdout)
    assert out["error"] is None
    assert "<sbml" in out["sbml"]
    assert out["pointer"] >= 2**31
