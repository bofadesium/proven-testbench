"""Runs a circuit in Verilator on every input, and compares it with an answer key."""
import importlib.util
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from rules import Port, check_size


@dataclass
class Result:
    cases: int
    failures: int
    first: dict | None  # the inputs, the expected outputs and the circuit's outputs of the first mismatch
    unsteady: int = 0  # the cases in which the outputs also depend on the inputs before them

    def __str__(self) -> str:
        if not self.failures:
            return f"all {self.cases:,} cases pass"
        if self.unsteady:
            return (f"{self._failing()}. The outputs also depend on the inputs before them, so the circuit has memory, "
                    "such as a latch")
        return self._failing()

    def _failing(self) -> str:
        shown = [", ".join(f"{name}={value}" for name, value in self.first[part].items())
                 for part in ("inputs", "expected", "got")]
        return (f"{self.failures:,} of {self.cases:,} cases fail, first at {shown[0]}: "
                f"expected {shown[1]}, got {shown[2]}")


def connections(ports: list[Port], bus: str) -> list[str]:
    """Connects ports to a bus. The first port gets the most significant bits, as in the answer key."""
    below, parts = sum(port.bits for port in ports), []
    for port in ports:
        below -= port.bits
        parts.append(f".{port.name}({bus}[{below} +: {port.bits}])")
    return parts


def testbench(name: str, inputs: list[Port], outputs: list[Port]) -> str:
    """Tries every input twice, first in order and then in a mixed order, and counts the inputs with a wrong output.

    A circuit that holds an old value, as a latch does, may be right in one order by luck.
    """
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    stride = int(2 ** n * 0.618) | 1  # it is odd, so its multiples get to every input once
    return f"""module testbench;
    logic [{n - 1}:0] in;
    logic [{m - 1}:0] out;
    logic [{m - 1}:0] key [0:{2 ** n - 1}];
    logic [{m - 1}:0] seen [0:{2 ** n - 1}];  // the outputs the first time
    bit failed [0:{2 ** n - 1}];
    string file;
    int failures = 0, unsteady = 0;

    {name} circuit ({', '.join(connections(inputs, 'in') + connections(outputs, 'out'))});

    initial begin
        if (!$value$plusargs("key=%s", file)) $fatal(1, "there is no +key=FILE");
        $readmemh(file, key);
        for (int i = 0; i < {2 ** n}; i++) begin
            in = i[{n - 1}:0];
            #1;
            seen[in] = out;
            failed[in] = out !== key[in];
            if (failed[in]) begin
                if (failures == 0) $display("FIRST %h %b %b", in, key[in], out);
                failures++;
            end
        end
        for (int i = 0; i < {2 ** n}; i++) begin
            in = {n}'(i * {stride});
            #1;
            if (out !== seen[in]) unsteady++;
            if (out !== key[in] && !failed[in]) begin
                if (failures == 0) $display("FIRST %h %b %b", in, key[in], out);
                failures++;
            end
        end
        $display("DONE %0d %0d", failures, unsteady);
        $finish;
    end
endmodule
"""


def split(word: str, ports: list[Port]) -> dict[str, str | int]:
    """Cuts a string of bits into ports. A bit may be x."""
    values = {}
    for port in ports:
        part, word = word[:port.bits], word[port.bits:]
        values[port.name] = int(part, 2) if set(part) <= {"0", "1"} else part
    return values


def simulate(name: str, inputs: list[Port], outputs: list[Port], source: str, key: list[int]) -> Result:
    """Raises an error unless the circuit builds, the key is complete and the run reaches its end."""
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    check_size(name, inputs)
    if len(key) != 2 ** n or not all(0 <= entry < 2 ** m for entry in key):
        raise ValueError(f"the answer key has {len(key)} entries, or an entry that is too large")
    bench = testbench(name, inputs, outputs)
    with ThreadPoolExecutor() as pool:  # a value that the circuit leaves undefined is 0 in one run and 1 in the other
        runs = list(pool.map(lambda undefined: run(source, bench, key, undefined), "01"))
    return max((result(name, inputs, outputs, printed) for printed in runs), key=lambda one: one.failures)


def result(name: str, inputs: list[Port], outputs: list[Port], printed: str) -> Result:
    """Reads what the testbench printed."""
    n = sum(port.bits for port in inputs)
    done = re.search(r"^DONE (\d+) (\d+)$", printed, re.M)
    if not done:
        raise RuntimeError(f"the simulation of {name} didn't finish:\n{printed}")
    first = re.search(r"^FIRST (\w+) (\w+) (\w+)$", printed, re.M)
    if first:
        first = {"inputs": split(f"{int(first[1], 16):0{n}b}", inputs),
                 "expected": split(first[2], outputs), "got": split(first[3], outputs)}
    return Result(2 ** n, int(done[1]), first, int(done[2]))


def verilator() -> tuple[str, dict]:
    """The command and the environment of Verilator 5, which the Python package of that name has.

    Without the package it is the one on the PATH, which has to be version 5 too.
    """
    package = importlib.util.find_spec("verilator")
    if not package:
        return "verilator", dict(os.environ)
    root = Path(package.origin).parent
    return str(root / "bin/verilator"), {**os.environ, "VERILATOR_ROOT": str(root)}


def set_at_once(source: str) -> dict[str, list[int]]:
    """The variables that a clocked block sets with = instead of <=, and the lines that do so.

    Another block that reads such a variable at the same clock edge gets its old or its new value, as the simulator likes.
    """
    command, environment = verilator()
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "circuit.sv").write_text(source)
        done = subprocess.run([command, "--lint-only", "-Wno-fatal", "-Wno-lint", "-Wwarn-BLKSEQ", "circuit.sv"],
                              cwd=folder, env=environment, capture_output=True, text=True)
    found, lines = {}, source.splitlines()
    for line, column in re.findall(r"^%Warning-BLKSEQ: circuit\.sv:(\d+):(\d+):", done.stderr, re.M):
        target = re.search(r"(\{[^{}]*\}|[\w.]+(\s*\[[^\[\]]*\])*)\s*$", lines[int(line) - 1][:int(column) - 1])
        for name in re.findall(r"(?<![\w.])[A-Za-z_]\w*", re.sub(r"\[[^\[\]]*\]", "", target[1])) if target else []:
            found.setdefault(name, set()).add(int(line))
    return {name: sorted(places) for name, places in found.items()}


def build(folder: Path, source: str, bench: str, undefined: str = "") -> list[str]:
    """Builds a circuit with a testbench, and returns the command that runs them in that folder.

    Undefined values are random with +verilator+rand+reset+2, unless they are given here as 0 or 1.
    """
    (folder / "circuit.sv").write_text(source)
    (folder / "testbench.sv").write_text(bench)
    command, environment = verilator()
    done = subprocess.run(
        [command, "--binary", "--timing", "-j", "0", "-O0", "-CFLAGS", "-std=c++20",
         "--x-initial", "unique", "--x-assign", undefined or "unique",
         "-MAKEFLAGS", "OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0",  # the build takes longer than the simulation
         "-Wno-fatal", "-Wno-lint", "--top-module", "testbench", "--Mdir", "build", "circuit.sv", "testbench.sv"],
        cwd=folder, env=environment, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"Verilator refused the circuit:\n{done.stderr}")
    return ["build/Vtestbench", *([f"+verilator+rand+reset+{undefined}"] if undefined else [])]


def run(source: str, bench: str, key: list[int] = (), undefined: str = "") -> str:
    """Builds a circuit with a testbench, and returns what the testbench prints."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "key.hex").write_text("".join(f"{entry:x}\n" for entry in key))
        simulation = subprocess.run([*build(folder, source, bench, undefined), "+key=key.hex"], cwd=folder,
                                    capture_output=True, text=True)
    if simulation.returncode:
        raise RuntimeError(f"the simulation failed:\n{simulation.stdout}{simulation.stderr}")
    return simulation.stdout


def responses(name: str, inputs: list[Port], outputs: list[Port], sources: list[str]) -> list[list[str]]:
    """The outputs of several versions of one circuit, as a string of bits for every input."""
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    renamed = [re.sub(rf"\bmodule\s+{name}\b", f"module {name}_{number}", source)
               for number, source in enumerate(sources)]
    copies = "\n".join(
        f"    logic [{m - 1}:0] out_{number};\n    {name}_{number} circuit_{number} ("
        + ", ".join(connections(inputs, "in") + connections(outputs, f"out_{number}")) + ");"
        for number in range(len(sources)))
    printed = run("\n".join(renamed), f"""module testbench;
    logic [{n - 1}:0] in;
{copies}

    initial begin
        for (int i = 0; i < {2 ** n}; i++) begin
            in = i[{n - 1}:0];
            #1;
            $display("OUT{' %b' * len(sources)}", {", ".join(f"out_{number}" for number in range(len(sources)))});
        end
        $finish;
    end
endmodule
""")
    lines = [line.split()[1:] for line in printed.splitlines() if line.startswith("OUT ")]
    if len(lines) != 2 ** n:
        raise RuntimeError(f"the simulation of {name} gave {len(lines)} of {2 ** n} answers")
    return [list(column) for column in zip(*lines)]
