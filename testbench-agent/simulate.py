"""Runs a design against an answer key in Verilator."""
import re
import subprocess
import tempfile
from pathlib import Path

CASES = 65536


def simulate(design: Path, testbench: Path, key: Path) -> dict:
    """Returns {"cases", "failures", "first"}; raises if the run itself is not trustworthy."""
    entries = key.read_text().split()
    if len(entries) != CASES or not all(re.fullmatch(r"[0-9a-f]{2}", e) for e in entries):
        raise ValueError(f"{key} is not a complete answer key ({len(entries)} entries)")
    with tempfile.TemporaryDirectory() as build:
        subprocess.run(
            ["verilator", "--binary", "--timing", "-Wall", "-Wno-DECLFILENAME", "--top-module", testbench.stem,
             "--Mdir", build, str(design.resolve()), str(testbench.resolve())],
            check=True, capture_output=True, text=True)
        run = subprocess.run([f"{build}/V{testbench.stem}", f"+key={key.resolve()}"],
                             check=True, capture_output=True, text=True)
    result = re.search(r"RESULT cases=(\d+) failures=(\d+)", run.stdout)
    if not result:
        raise RuntimeError("the simulation did not finish:\n" + run.stdout + run.stderr)
    first = re.search(r"FIRST_MISMATCH (.*)", run.stdout)
    return {"cases": int(result[1]), "failures": int(result[2]), "first": first and first[1]}
