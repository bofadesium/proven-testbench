"""Runs a circuit in Verilator on every input, and compares it with an answer key."""
import hashlib
import importlib.util
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from rules import Port, check_size

PAIRS = 8  # with no more input bits than this, every input is tried after every other one
SEEDS = 16  # runs with random undefined values


@dataclass
class Result:
    cases: int
    failures: int
    first: dict | None  # the inputs, the expected outputs and the circuit's outputs of the first mismatch
    unsteady: int = 0  # the cases in which the outputs also depend on the inputs before them
    built: bool = False  # whether this is about the netlist that Yosys makes, and not about the source

    def __str__(self) -> str:
        if not self.failures:
            return f"all {self.cases:,} cases pass"
        if self.unsteady:
            return (f"{self._failing()}. The outputs also depend on the inputs before them, so the circuit has memory, "
                    "such as a latch")
        return self._failing()

    def _failing(self) -> str:
        where = "as Yosys builds it for hardware, " if self.built else ""
        shown = [", ".join(f"{name}={value}" for name, value in self.first[part].items())
                 for part in ("inputs", "expected", "got")]
        return (f"{where}{self.failures:,} of {self.cases:,} cases fail, first at {shown[0]}: "
                f"expected {shown[1]}, got {shown[2]}")


def connections(ports: list[Port], bus: str) -> list[str]:
    """Connects ports to a bus. The first port gets the most significant bits, as in the answer key."""
    below, parts = sum(port.bits for port in ports), []
    for port in ports:
        below -= port.bits
        parts.append(f".{port.name}({bus}[{below} +: {port.bits}])")
    return parts


def testbench(name: str, inputs: list[Port], outputs: list[Port], versions: tuple[str, ...] = ()) -> str:
    """Tries every input in several orders, and counts the inputs with a wrong output, for the circuit or for several versions.

    A circuit that holds an old value, as a latch does, may be right in one order by luck.
    """
    n, m, versions = sum(port.bits for port in inputs), sum(port.bits for port in outputs), versions or (name,)
    stride = int(2 ** n * 0.618) | 1  # it is odd, so its multiples get to every input once
    circuits = "\n".join(f"    {version} circuit_{number} ("
                         + ", ".join(connections(inputs, "in") + connections(outputs, f"out_{number}")) + ");"
                         for number, version in enumerate(versions))
    pairs = f"""
        for (int i = 0; i < {2 ** n}; i++) for (int j = 0; j < {2 ** n}; j++) begin  // every input after every other one
            in = i[{n - 1}:0];
            #1 in = j[{n - 1}:0];
            #1 look(0);
        end""" if n <= PAIRS else ""
    return f"""module testbench;
    localparam int versions = {len(versions)};
    logic [{n - 1}:0] in;
    wire [{m - 1}:0] {', '.join(f'out_{number}' for number in range(len(versions)))};
    wire [versions - 1:0][{m - 1}:0] out = {{{', '.join(f'out_{number}' for number in reversed(range(len(versions))))}}};
    logic [{m - 1}:0] key [0:{2 ** n - 1}];
    logic [{m - 1}:0] seen [0:versions - 1][0:{2 ** n - 1}];  // the outputs the first time
    bit failed [0:versions - 1][0:{2 ** n - 1}], moved [0:versions - 1][0:{2 ** n - 1}];
    int failures [0:versions - 1], unsteady [0:versions - 1];
    string file;

{circuits}

    task look(input bit first);
        for (int v = 0; v < versions; v++) begin
            if (first) seen[v][in] = out[v];
            if (out[v] !== seen[v][in] && !moved[v][in]) begin
                moved[v][in] = 1;
                unsteady[v]++;
            end
            if (out[v] !== key[in] && !failed[v][in]) begin
                if (failures[v] == 0) $display("FIRST %0d %h %b %b", v, in, key[in], out[v]);
                failed[v][in] = 1;
                failures[v]++;
            end
        end
    endtask

    initial begin
        if (!$value$plusargs("key=%s", file)) $fatal(1, "there is no +key=FILE");
        $readmemh(file, key);
        for (int i = 0; i < {2 ** n}; i++) begin
            in = i[{n - 1}:0];
            #1 look(1);
        end
        for (int i = 0; i < {2 ** n}; i++) begin
            in = {n}'(i * {stride});
            #1 look(0);
        end{pairs}
        for (int v = 0; v < versions; v++) $display("DONE %0d %0d %0d", v, failures[v], unsteady[v]);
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


def simulate(name: str, inputs: list[Port], outputs: list[Port], source: str, key: list[int], netlist: str = "") -> Result:
    """Compares a circuit with a key, and also what Yosys builds from it, if its netlist is given.

    The source alone isn't enough: it can have parts that only a simulator sees, and a simulator gives an output that nothing
    drives a value. Raises an error unless the circuit builds, the key is complete and the run reaches its end.
    """
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    check_size(name, inputs)
    if len(key) != 2 ** n or not all(0 <= entry < 2 ** m for entry in key):
        raise ValueError(f"the answer key has {len(key)} entries, or an entry that is too large")
    versions = (name,)
    if netlist:
        built = f"{name}_as_built"
        while re.search(rf"\b{built}\b", source):
            built += "_"
        versions, source = (name, built), source + "\n" + re.sub(rf"\bmodule\s+{name}\b", f"module {built}", netlist)
    bench = testbench(name, inputs, outputs, versions)

    def runs(undefined: str) -> list[str]:
        """What is undefined is 0 everywhere in the first build. In the other one it is 1, and then random.

        Two undefined values that are always the same would hide that an output depends on them.
        """
        values = [(undefined, 1)] if undefined else [("1", 1), *(("2", seed) for seed in range(1, SEEDS + 1))]
        return run(source, bench, key, undefined,
                   [[f"+verilator+rand+reset+{value}", f"+verilator+seed+{seed}"] for value, seed in values])

    with ThreadPoolExecutor() as pool:
        printed = [text for texts in pool.map(runs, ("0", "")) for text in texts]
    results = [[result(name, inputs, outputs, text, version) for text in printed] for version in range(len(versions))]
    source_result, *others = [max(some, key=lambda one: one.failures) for some in results]
    return next((one for one in (source_result, *others) if one.failures), source_result)


def result(name: str, inputs: list[Port], outputs: list[Port], printed: str, version: int = 0) -> Result:
    """Reads what the testbench printed about one version of the circuit."""
    n = sum(port.bits for port in inputs)
    done = re.search(rf"^DONE {version} (\d+) (\d+)$", printed, re.M)
    if not done:
        raise RuntimeError(f"the simulation of {name} didn't finish" + (f":\n{printed}" if printed.strip() else ". Maybe the circuit calls $finish"))
    first = re.search(rf"^FIRST {version} (\w+) (\w+) (\w+)$", printed, re.M)
    if first:
        first = {"inputs": split(f"{int(first[1], 16):0{n}b}", inputs),
                 "expected": split(first[2], outputs), "got": split(first[3], outputs)}
    return Result(2 ** n, int(done[1]), first, int(done[2]), bool(version))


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


def build(folder: Path, source: str, bench: str, undefined: str = "", top: str = "testbench") -> list[str]:
    """Builds a circuit with a testbench, and returns the command that runs them in that folder.

    A register or wire that nothing sets is random with +verilator+rand+reset+2. An x in the source is random too, unless it is
    given here as 0 or 1.
    """
    (folder / "circuit.sv").write_text(source)
    (folder / "testbench.sv").write_text(bench)
    command, environment = verilator()
    done = subprocess.run(
        [command, "--binary", "--timing", "-j", "0", "-O0", "-CFLAGS", "-std=c++20",
         "--x-initial", "unique", "--x-assign", undefined or "unique",
         "-MAKEFLAGS", "OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0",  # the build takes longer than the simulation
         "-Wno-fatal", "-Wno-lint", "--top-module", top, "--Mdir", "build", "circuit.sv", "testbench.sv"],
        cwd=folder, env=environment, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"Verilator refused the circuit:\n{done.stderr}")
    return [f"build/V{top}"]


def sealed(bench: str, source: str) -> tuple[str, str, str]:
    """Gives a testbench a name and a mark for its lines that a circuit can't know. Returns it with both.

    So a module in the circuit's file can't stand in for the testbench, and what the circuit prints doesn't count. They come
    from the text of both, and not from chance, because the simulator's random values depend on the name.
    """
    code = hashlib.sha256((bench + source).encode()).hexdigest()
    top, mark = f"testbench_{code[:16]}", code[16:32]
    return re.sub(r"\bmodule testbench\b", f"module {top}", bench).replace('$display("', f'$display("{mark} '), top, mark


def own_lines(printed: str, mark: str) -> str:
    """What the testbench printed, without its mark."""
    return "\n".join(line.removeprefix(mark + " ") for line in printed.splitlines() if line.startswith(mark + " "))


def run(source: str, bench: str, key: list[int] = (), undefined: str = "", runs: list[list[str]] = [[]]) -> list[str]:
    """Builds a circuit with a testbench, and returns what the testbench prints in each run, by the options of the runs."""
    bench, top, mark = sealed(bench, source)
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "key.hex").write_text("".join(f"{entry:x}\n" for entry in key))
        command = build(folder, source, bench, undefined, top)
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            done = list(pool.map(lambda options: subprocess.run([*command, *options, "+key=key.hex"], cwd=folder,
                                                                capture_output=True, text=True), runs))
    for simulation in done:
        if simulation.returncode:
            raise RuntimeError(f"the simulation failed:\n{simulation.stdout}{simulation.stderr}")
    return [own_lines(simulation.stdout, mark) for simulation in done]


def responses(name: str, inputs: list[Port], outputs: list[Port], sources: list[str]) -> list[list[str]]:
    """The outputs of several versions of one circuit, as a string of bits for every input."""
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    renamed = [re.sub(rf"\bmodule\s+{name}\b", f"module {name}_{number}", source)
               for number, source in enumerate(sources)]
    copies = "\n".join(
        f"    logic [{m - 1}:0] out_{number};\n    {name}_{number} circuit_{number} ("
        + ", ".join(connections(inputs, "in") + connections(outputs, f"out_{number}")) + ");"
        for number in range(len(sources)))
    printed, = run("\n".join(renamed), f"""module testbench;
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
