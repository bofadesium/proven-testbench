"""Tests a circuit with memory on sequences of inputs, and looks for the shortest one that breaks its contract.

The testbench has the contract in it: it keeps the counts and lists, and checks the rules before every clock edge. It reads
the inputs from a file, so one build serves for many tests.
"""
import random
import re
import subprocess
import tempfile
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from clocked import ClockedContract
from facts import State
from rules import Port, evaluate
from simulate import build, split

SEQUENCES, STEPS = 2000, 100  # that a circuit has to pass
SHOWN = 16  # words of a memory in the table of an example run
EFFORT = 2_000_000  # steps to simulate while a failing sequence is made shorter
Step = tuple[int, ...]  # a value for each input


@dataclass
class Failure:
    """The shortest failing sequence that was found, and what the ports showed at each step of it."""
    steps: list[Step]
    moments: list[dict]
    wrong: dict  # the outputs that are wrong at the last step, and what they have to be, or None for a word that isn't there


@dataclass
class TestResult:
    sequences: int
    steps: int  # of each sequence
    failing: int
    failure: Failure | None

    def __str__(self) -> str:
        if not self.failing:
            return f"all {self.sequences:,} random sequences of {self.steps} steps pass"
        return f"{self.failing:,} of {self.sequences:,} random sequences fail"


def declared(port: Port, name: str = "") -> str:
    return f"logic {f'[{port.bits - 1}:0] ' if port.bits > 1 else ''}{name or port.name}"


def testbench(contract: ClockedContract, inside: dict[str, str] = {}) -> str:
    """Checks the circuit against the contract. Each line of the input file has the reset and the inputs of one step.

    inside has more to show for an example run: registers and words of memory, with the place of each in the circuit.
    """
    (reset, active), clock = contract.reset, contract.clock
    ports = contract.inputs + contract.outputs
    wires = ", ".join(f".{name}({name})" for name in (clock, reset, *(port.name for port in ports)))
    inputs, outputs = (", ".join(port.name for port in some) for some in (contract.inputs, contract.outputs))
    taken = {clock, reset, *contract.ports, *(f"{port.name}_wanted" for port in contract.outputs)}

    def own(name: str) -> str:
        """A name for something of the testbench, which a port or a count of the circuit may have already."""
        while name in taken:
            name += "_"
        return name

    word, name_of_file, file, line, show, circuit = map(own, ("in", "name", "file", "line", "show", "circuit"))
    lines = [f"// Checks {contract.name} against its contract.", "module testbench;", f"    logic {clock} = 0, {reset};",
             *(f"    {declared(port)};" for port in ports),
             *(f"    {declared(port, port.name + '_wanted')};" for port in contract.outputs), "",
             f"    {contract.name} {circuit} ({wires});", ""]
    if contract.counts:
        lines += ["    // what the contract counts and lists since the last reset", f"    int unsigned {', '.join(contract.counts)};"]
    lines += [f"    {declared(contract.ports[name])} [$];" for name in contract.lists]
    lines += ["", f"    logic [{max(sum(port.bits for port in contract.inputs), 1) - 1}:0] {word};", f"    string {name_of_file};",
              f"    int {file}, {line} = 0;", f"    bit {show};", "", "    initial begin",
              f'        if (!$value$plusargs("inputs=%s", {name_of_file})) $fatal(1, "there is no +inputs=FILE");',
              f'        {show} = $test$plusargs("show") != 0;', f'        {file} = $fopen({name_of_file}, "r");',
              f'        while ($fscanf({file}, "%b %b", {reset}, {word}) == 2) begin',
              *([f"            {{{inputs}}} = {word};"] if inputs else []), "            #1;",
              f'            if ({show}) $display("SHOW %b{" %0d" * len(inside)}", '
              f"{', '.join([f'{{{outputs}}}', *(f'{circuit}.{path}' for path in inside.values())])});",
              f"            if ({'' if active else '!'}{reset}) begin", *(f"                {name} = 0;" for name in contract.counts),
              *(f"                {name}.delete();" for name in contract.lists), "            end else begin"]
    for rule in contract.written:
        for name, value in rule["then"].items():
            items = re.findall(r"\b(" + "|".join(contract.lists) + r")\[([^\[\]]*)\]", str(value)) if contract.lists else []
            inside_list = " && ".join(f"({index}) < {contract.lists[one][0]}" for one, index in items)
            when = f"if ({rule['when']}) " if "when" in rule else ""
            lines += [f"                {when}begin", f"                    {name}_wanted = {value};"]
            if items:  # otherwise the list has no such word, and any output is wrong
                lines.append(f'                    if (!({inside_list})) $display("WRONG %0d {name} none", {line}); else')
            lines += [f'                    if ({name} !== {name}_wanted) $display("WRONG %0d {name} %b", {line}, {name}_wanted);',
                      "                end"]
    for name, (_, when) in contract.counts.items():
        takes = [f"{one}.push_back({word}); " for one, (count, word) in contract.lists.items() if count == name]
        lines.append(f"                if ({when}) begin {''.join(takes)}{name}++; end")
    edge = [f"#1 {clock} = 1;", f"#1 {clock} = 0;"]
    lines += ["            end", *(f"            {text}" for text in edge)]
    if contract.clocks > 1:
        over = " ".join(f"{name} = {value};" for name, value in ((reset, 1 - active), *((name, 0) for name in contract.pulses)))
        lines += [f"            #1 {over}", f"            repeat ({contract.clocks - 1}) begin",
                  *(f"                {text}" for text in edge), "            end"]
    lines += [f"            {line}++;", "        end", f'        $display("DONE %0d", {line});', "        $finish;", "    end", "endmodule"]
    return "\n".join(lines) + "\n"


class Tester:
    """A circuit with its testbench, built once."""

    def __init__(self, contract: ClockedContract, source: str, inside: dict[str, str] = {}):
        self.contract, self.inside, self.folder = contract, inside, tempfile.TemporaryDirectory()
        try:
            self.command = build(Path(self.folder.name), source, testbench(contract, inside))
        except RuntimeError:  # the simulator may not know a register by the name that Yosys gave it
            if not inside:
                raise
            self.inside, self.command = {}, build(Path(self.folder.name), source, testbench(contract))

    def __enter__(self) -> "Tester":
        return self

    def __exit__(self, *_) -> None:
        self.folder.cleanup()

    def lines(self, steps: list[Step]) -> list[str]:
        """A sequence as the testbench reads it: a reset first, and then a line for each step."""
        active = self.contract.reset[1]
        return [f"{level} " + ("".join(f"{value:0{port.bits}b}" for port, value in zip(self.contract.inputs, step)) or "0")
                for level, step in [(active, steps[0]), *((1 - active, step) for step in steps)]]

    def run(self, sequences: list[list[Step]], *options: str) -> tuple[list[int | None], list[str]]:
        """The first step of each sequence at which an output is wrong, and the lines that the testbench printed."""
        lines, starts = [], []
        for steps in sequences:
            starts.append(len(lines) + 1)
            lines += self.lines(steps)
        (Path(self.folder.name) / "inputs.txt").write_text("\n".join(lines) + "\n")
        done = subprocess.run([*self.command, "+inputs=inputs.txt", "+verilator+rand+reset+2", *options],
                              cwd=self.folder.name, capture_output=True, text=True)
        if f"DONE {len(lines)}" not in done.stdout:
            raise RuntimeError(f"the simulation didn't finish:\n{done.stdout[-2000:]}{done.stderr[-2000:]}")
        printed = done.stdout.splitlines()
        wrong = sorted({int(line.split()[1]) for line in printed if line.startswith("WRONG")})
        first, at = [], 0
        for start, end in zip(starts, [*(start - 1 for start in starts[1:]), len(lines)]):
            while at < len(wrong) and wrong[at] < start:
                at += 1
            first.append(wrong[at] - start if at < len(wrong) and wrong[at] < end else None)
        return first, printed

    def test(self, sequences: int = SEQUENCES, steps: int = STEPS, seed: int = 1) -> TestResult:
        """Runs random sequences, and makes a failing one as short as it gets."""
        chosen = random.Random(seed)
        tried = [random_steps(chosen, self.contract.inputs, steps) for _ in range(sequences)]
        first, _ = self.run(tried)
        failing = [some[:end + 1] for some, end in zip(tried, first) if end is not None]
        return TestResult(sequences, steps, len(failing), self.shortest(min(failing, key=len)) if failing else None)

    def fails(self, steps: list[Step]) -> Failure | None:
        """Whether one sequence breaks the contract."""
        end = self.run([steps])[0][0]
        return None if end is None else self.shortest(steps[:end + 1])

    def last(self, steps: list[Step]) -> str:
        """What the ports show and the registers hold before the last step of a sequence."""
        shown = self._shown(steps, self.run([steps], "+show")[1])[1:]
        (ports, inside), (counts, _) = shown[-1], history(self.contract, [moment for moment, _ in shown])[-1]
        values = ", ".join(f"{name} is {value}" for name, value in (ports | counts | inside).items() if " " not in name)
        return f"{values}.{left_open(self.contract, ports, counts)}"

    def shortest(self, steps: list[Step]) -> Failure:
        """Leaves out steps and sets inputs to 0, in ever smaller parts, for as long as an output is still wrong at the end."""
        def size(some):
            return len(some), sum(value != 0 for step in some for value in step), sum(map(sum, some))

        part, effort = max(len(steps) // 2, 1), EFFORT
        while part and effort > 0:
            tried = []
            for at in range(0, len(steps), max(part // 2, 1)):
                before, some, after = steps[:at], steps[at:at + part], steps[at + part:]
                tried += [before + after] if before + after else []
                for place in range(len(self.contract.inputs)):
                    values = {0, 1, some[0][place] // 2} if part == 1 else {0}
                    tried += [before + [(*step[:place], value, *step[place + 1:]) for step in some] + after
                              for value in values if any(step[place] > value for step in some)]
            first, _ = self.run(tried)
            effort -= sum(map(len, tried))
            best = min((some[:end + 1] for some, end in zip(tried, first) if end is not None), key=size, default=steps)
            if size(best) < size(steps):
                steps = best
                part = min(part, max(len(steps) // 2, 1))
            else:
                part //= 2
        printed = self.run([steps], "+show")[1]
        wrong = {}
        for line in printed:
            kind, *rest = line.split() or [""]
            if kind == "WRONG" and int(rest[0]) == len(steps):
                wrong[rest[1]] = None if rest[2] == "none" else int(rest[2], 2)
        return Failure(steps, [moment for moment, _ in self._shown(steps, printed)[1:]], wrong)

    def _shown(self, steps: list[Step], printed: list[str]) -> list[tuple[dict, dict]]:
        """What the ports show at the reset and at each step of a sequence, and what is inside."""
        names, found = [port.name for port in self.contract.inputs], []
        for step, line in zip([steps[0], *steps], [line for line in printed if line.startswith("SHOW")]):
            _, outputs, *inside = line.split()
            found.append((dict(zip(names, step)) | split(outputs, self.contract.outputs), dict(zip(self.inside, map(int, inside)))))
        return found

    @cached_property
    def example(self) -> "Example":
        """A random run with much to see: every flag is on and off in it, and each count of the contract gets far."""
        chosen, contract, length, tries = random.Random(1), self.contract, 40, 50
        runs = [random_steps(chosen, contract.inputs, length, 99) for _ in range(tries)]
        printed = [line for line in self.run(runs, "+show")[1] if line.startswith("SHOW")]

        def seen(number):
            moments = [moment for moment, _ in self._shown(runs[number], printed[number * (length + 1):])[1:]]
            flags = sum(len({moment[port.name] for moment in moments}) for port in contract.outputs if port.bits == 1)
            last = list(history(contract, moments)[-1][0].values())
            return flags, min(last, default=0), sum(last)

        steps = runs[max(range(tries), key=seen)]
        one, other = (self._shown(steps, self.run([steps], "+show", f"+verilator+seed+{seed}")[1]) for seed in (1, 2))
        return Example(contract, one[0], one[1:], other[1:])


@dataclass
class Example:
    """A run of a circuit, simulated twice with other values at power-up. A reset leaves open what differs.

    Each step has what the ports show, and what the registers and the words of memory hold.
    """
    contract: ClockedContract
    reset: tuple[dict, dict]  # the first simulation before the reset
    first: list[tuple[dict, dict]]
    second: list[tuple[dict, dict]]

    def states(self) -> list[list[State]]:
        """Both simulations, as a fact about the registers sees them."""
        return [[self.state(*shown, *before) for shown, before in zip(run, history(self.contract, [moment for moment, _ in run]))]
                for run in (self.first, self.second)]

    def state(self, moment: dict, inside: dict, counts: dict = {}, lists: dict = {}) -> State:
        registers, memories = {port.name: moment[port.name] for port in self.contract.outputs}, {}
        for name, value in inside.items():
            memory, _, number = name.partition(" ")
            if number:
                memories.setdefault(memory, []).append(value)
            else:
                registers[name] = value
        return State(counts, lists, registers, memories)

    def left_open(self, step: int) -> str:
        return left_open(self.contract, self.first[step - 1][0], self.states()[0][step - 1].counts)

    def text(self) -> str:
        """The run as a table. A ? is a value that the reset leaves open."""
        contract, rows, before = self.contract, [], history(self.contract, [moment for moment, _ in self.first])
        for one, other, (counts, _) in zip(self.first, self.second, before):
            cells, others = {}, other[0] | counts | other[1]
            for name, value in (one[0] | counts | one[1]).items():  # the words of a memory share a cell
                cells.setdefault(name.partition(" ")[0], []).append(str(value) if value == others[name] else "?")
            rows.append([len(rows) + 1, *(",".join(cell[:SHOWN]) + ",..." * (len(cell) > SHOWN) for cell in cells.values())])
        return aligned([[contract.moment.split()[-1], *cells], *rows])


def random_steps(chosen: random.Random, inputs: list[Port], steps: int, largest: int = 0) -> list[Step]:
    """Random inputs. Each input of one bit is mostly on for a while, then mostly off, so that a queue fills and drains."""
    found = []
    while len(found) < steps:
        often = [chosen.choice((0.05, 0.5, 0.95)) for _ in inputs]
        for _ in range(chosen.randint(4, 40)):
            found.append(tuple(int(chosen.random() < p) if port.bits == 1 else
                               chosen.randint(1, min(largest or 2 ** port.bits, 2 ** port.bits - 1))
                               for port, p in zip(inputs, often)))
    return found[:steps]


def history(contract: ClockedContract, moments: list[dict]) -> list[tuple[dict, dict]]:
    """The counts and lists of the contract before each step."""
    counts, lists, found = dict.fromkeys(contract.counts, 0), {name: [] for name in contract.lists}, []
    for moment in moments:
        found.append((counts, lists))
        now = {name for name, (when, _) in contract.counts.items() if evaluate(when, moment, contract.ports)}
        lists = {name: words + [moment[contract.lists[name][1]]] if contract.lists[name][0] in now else words
                 for name, words in lists.items()}
        counts = {name: count + (name in now) for name, count in counts.items()}
    return found


def told(contract: ClockedContract, moment: dict, counts: dict) -> set[str]:
    """The outputs that the contract has a rule for at one moment."""
    return {name for rule in contract.rules if evaluate(rule.when, moment | counts, contract.ports) for name in rule.then}


def left_open(contract: ClockedContract, moment: dict, counts: dict) -> str:
    """Says which outputs can be anything at one moment, and why."""
    return "".join(f" At that {contract.moment} {port.name} can be anything, because the contract only has a rule for it when "
                   + " or when ".join(rule["when"] for rule in contract.written if port.name in rule["then"]) + "."
                   for port in contract.outputs if port.name not in told(contract, moment, counts))


def table(contract: ClockedContract, failure: Failure) -> str:
    """A failing sequence as a table. Equal steps share a line, and a dash is an output that is free."""
    groups = []
    for number, (moment, (counts, _)) in enumerate(zip(failure.moments, history(contract, failure.moments)), 1):
        fixed = {port.name for port in contract.inputs} | told(contract, moment, counts)
        cells = [moment[port.name] if port.name in fixed else "-" for port in contract.inputs + contract.outputs]
        if groups and groups[-1][1] == cells and number < len(failure.moments):
            groups[-1][0][1] = number
        else:
            groups.append(([number, number], cells))
    head = [contract.moment.split()[-1], *(port.name for port in contract.inputs + contract.outputs)]
    rows = [[first if first == last else f"{first}-{last}", *cells] for (first, last), cells in groups]
    wrong = [f"{name} has to be {value}" if value is not None else f"there is no word for {name}"
             for name, value in failure.wrong.items()]
    return aligned([head, *rows]) + f"\nAt {head[0]} {len(failure.steps)}, {' and '.join(wrong)}."


def aligned(rows: list[list]) -> str:
    widths = [max(len(str(cell)) for cell in column) for column in zip(*rows)]
    return "\n".join("  ".join(str(cell).rjust(width) for cell, width in zip(row, widths)) for row in rows)
