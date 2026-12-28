"""Runs march tests on the circuit in rtl/ with planted faults, and compares every outcome with what AnTT has proven."""
import importlib.util
import os
import re
import subprocess
import tempfile
from pathlib import Path

from march import FAULTS, STARTS, March
from prover import Verdict

RTL = Path(__file__).resolve().parent / "rtl"


def key(verdict: Verdict) -> list[int]:
    """Whether a read has to come out wrong, for each {kind, d, x, aggressor is lower, its bit, the victim's bit}. A kind that
    has no d or no x ignores it. Kinds 0 and 15 are memories without a fault."""
    found = {(fault.kind.number, *fault.bits, *start): seen for fault in FAULTS
             for start, seen in zip(STARTS, verdict.noticed[fault.name])}
    uses = {fault.kind.number: fault.kind.uses for fault in FAULTS}
    entries = []
    for address in range(512):
        kind, bits = address >> 5, {"d": address >> 4 & 1, "x": address >> 3 & 1}
        start = (address >> 2 & 1, address >> 1 & 1, address & 1)
        entries.append(int(found[(kind, *(bits[use] for use in uses[kind]), *start)] if kind in uses else not verdict.fair))
    return entries


def verilate(folder: Path, top: str, *arguments: str | Path) -> Path:
    """Compiles a testbench with Verilator 5: with the one from the Python package of that name, or else the one on the PATH."""
    command, environment = "verilator", dict(os.environ)
    if package := importlib.util.find_spec("verilator"):
        root = Path(package.origin).parent
        command, environment["VERILATOR_ROOT"] = root / "bin" / "verilator", str(root)
    done = subprocess.run([command, "--binary", "-Wno-fatal", "-O3", "-CFLAGS", "-std=c++20", "--build-jobs", "4",
                           "--Mdir", folder, "--top-module", top, *arguments], env=environment, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"Verilator refused the circuit:\n{done.stderr[-2000:]}")
    return folder / f"V{top}"


def build(address_bits: int, folder: Path) -> Path:
    """Compiles the testbench for a memory of 2**address_bits cells."""
    return verilate(folder, "march_tb", "-Wall", f"-GADDRESS_BITS={address_bits}",
                    *(RTL / name for name in ("march_tb.sv", "march_engine.sv", "faulty_ram.sv")))


def run(program: Path, test: March, verdict: Verdict, pairs: int = 0, dump: bool = False) -> tuple[int, int, str]:
    """How many runs there were, how many of them went another way than AnTT says, and the whole output."""
    with tempfile.TemporaryDirectory() as scratch:
        (steps := Path(scratch) / "steps.hex").write_text("".join(f"{word:02x}\n" for word in test.words()))
        (answers := Path(scratch) / "key.bin").write_text("".join(f"{entry}\n" for entry in key(verdict)))
        done = subprocess.run([program, f"+test={steps}", f"+key={answers}", f"+pairs={pairs}", f"+dump={int(dump)}"],
                              capture_output=True, text=True)
    found = re.search(r"CELLS \d+ RUNS (\d+) WRONG (\d+)", done.stdout)
    if done.returncode or not found:
        raise RuntimeError(f"The simulation didn't finish:\n{(done.stdout + done.stderr)[-2000:]}")
    return int(found[1]), int(found[2]), done.stdout
