"""Translates a SystemVerilog circuit with memory into functions of AnTT.

Yosys reads the circuit and gives its netlist: registers, memories, and operators on words. Each becomes the same thing
in AnTT, where a word is a natural number, a single bit is a Bool, and a memory is a function from addresses to words.
What Yosys leaves undefined becomes an unknown input, so a proof holds for any value there.
"""
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from clauses import spelled
from rules import Port, uncommented

READER = "read_slang -j 1 --top {name} circuit.sv; "  # goes by the standard, and refuses some code, such as a mix of = and <=
OLD_READER = "read_verilog -sv -defer -noblackbox circuit.sv; "
YOSYS = ("hierarchy -check -top {name}; proc; flatten; bwmuxmap; opt -keepdc -nodffe -nosdff; "
         "memory_collect; async2sync; dffunmap; pmuxtree; opt_clean; check -assert; write_json netlist.json; "
         "write_verilog -noattr netlist.v")
AS_BUILT = ("hierarchy -check -top {name}; proc -noopt; flatten; bwmuxmap; simplemap t:$buf; "
            # In a copy, constants become parts, too. So the check there sees everything that drives a wire.
            "design -push-copy; hilomap -locell tied_to_0 y -hicell tied_to_1 y; tribuf -merge -logic; add -mod tied_to_0 tied_to_1; "
            "add -output y 1 tied_to_0 tied_to_1; tee -q -o drivers.txt check {name}; write_json drivers.json; "
            "design -pop; opt_expr -keepdc; tribuf -merge -logic; opt_clean; delete t:$print t:$check; "
            "tee -q -o check.txt check; write_json netlist.json; write_verilog -noattr netlist.v")
ONE_SHOWN = "A simulation may show the value of only one of them"
REFUSED = "Yosys refused the circuit: "
COMPARE = {"$eq": "eqb {0} {1}", "$ne": "not (eqb {0} {1})", "$lt": "ltb {0} {1}", "$le": "leb {0} {1}",
           "$gt": "ltb {1} {0}", "$ge": "leb {1} {0}"}
BITWISE = {"$and": "bit_and", "$or": "bit_or", "$xor": "bit_xor"}
UNNAMED = "wire-"  # begins the name of a wire that has none in the source
WORDS = 64  # a memory with no more words than this can be looked into during a simulation


class NetlistError(Exception):
    """A circuit that can't be translated, with the reason."""


def read(source: str, name: str, script: str = YOSYS) -> tuple[dict, str, dict[str, str]]:
    """The netlist of a circuit, as Yosys gives it in JSON and in Verilog, and the other files that the script writes."""
    try:
        return run(READER + script, source, name)
    except NetlistError as error:
        if "check -assert" in str(error):
            raise
        try:
            return run(OLD_READER + script, source, name)
        except NetlistError as other:
            raise NetlistError(f"{error}. Its older reader: {str(other).removeprefix(REFUSED)}") from None


def run(script: str, source: str, name: str) -> tuple[dict, str, dict[str, str]]:
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "circuit.sv").write_text("`undef YOSYS " + source)  # what is only for Yosys says nothing about other tools
        done = subprocess.run([sys.executable, "-c", "import sys, yowasp_yosys; sys.exit(yowasp_yosys.run_yosys(sys.argv[1:]))",
                               "-q", "-p", script.format(name=name)], cwd=folder, capture_output=True, text=True)
        log = done.stdout + done.stderr
        if done.returncode:
            errors = [line for line in log.splitlines() if "ERROR" in line]
            raise NetlistError(REFUSED + (errors or [done.stderr])[0])
        for port, bits, wanted in re.findall(r"Resizing cell port (\S+) from (\d+) bits? to (\d+) bits?", log):
            if int(bits) < int(wanted):  # the old reader cuts off the carry of a sum that goes straight into a port
                raise NetlistError(f"Yosys may leave out the top bits of what goes into {port}")
        files = {path.name: path.read_text() for path in Path(folder).iterdir()} | {"log": log}
        return json.loads(files["netlist.json"])["modules"][name], files["netlist.v"], files


@dataclass
class Built:
    """What Yosys makes of a circuit, as a tool for an FPGA would."""
    verilog: str  # its netlist, in which an output that isn't driven is undefined. Empty if Yosys refuses the circuit
    memory: str  # what holds an old value, or nothing
    problem: str = ""  # why there is no netlist, or why it may be wrong
    divides: bool = False  # by something that isn't a constant, and that may be 0
    conflict: str = ""  # which parts of the circuit drive the same wire. That can't be hardware, though a simulation may pass


def as_built(source: str, name: str) -> Built:
    """Has Yosys build a circuit without translating it. This also finds memory without a test."""
    try:
        module, verilog, files = read(source, name, AS_BUILT)
    except NetlistError as error:
        latch = re.search(r"Latch inferred for signal `\S*?\.\\?([^.']+)'", str(error))  # in an always_comb block, which it refuses
        return Built("", f"a latch for {latch[1]}" if latch else "", str(error))
    cells = module["cells"].values()
    found = {"latch" if "latch" in cell["type"] or cell["type"] == "$sr" else "register" for cell in cells
             if re.match(r"\$(\w*dff\w*|\w*latch\w*|sr|ff|mem(wr)?(_v2)?)$", cell["type"])}
    for loop in files["check.txt"].split("found logic loop")[1:]:
        steps, wire = re.findall(r"cell \S+ \(\$(\w+)\).*\n +(\w+)", loop), re.search(r"wire \\(\S+)", loop)
        holds = all(cell in ("mux", "pmux") and port != "S" for cell, port in steps)  # it only chooses between its old value and others
        found.add(f"latch for {wire[1]}" if holds and wire else "loop without a register")
    divides = any(cell["type"] in ("$div", "$mod", "$divfloor", "$modfloor") and set(cell["connections"]["B"]) - {"0", "1"}
                  for cell in cells)
    return Built(re.sub(r"\b\d+'s?[bh][0-9a-fxz]*z[0-9a-fxz]*", lambda number: number[0].replace("z", "x"), verilog),
                 " and ".join(f"a {kind}" for kind in sorted(found)), simulated_in(files["log"]), divides,
                 conflict_in(json.loads(files["drivers.json"])["modules"][name], files["drivers.txt"]))


def conflict_in(module: dict, notes: str) -> str:
    """The parts of a circuit that drive the same wire, by what Yosys notes before it tidies up. A tool for an FPGA refuses that."""
    for wire, bit, unknown, drivers in re.findall(
            r"(?:multiple conflicting drivers for [^\s.]+\.\\?(\S+?)(?: \[(\d+)\])?|conflicting with a constant \d+'(\w) driver):\n"
            r"((?: {4}.*\n)+)", notes):
        parts = [f"a constant {unknown}"] * bool(unknown)
        for one in drivers.splitlines():
            cell, port, tied = (re.search(wanted, one) for wanted in (r"of cell (\S+)", r"module input (.+)\[\d+\]", r"\(tied_to_(\d)\)"))
            line = cell and re.search(r"circuit\.sv:(\d+)", module["cells"][cell[1]]["attributes"].get("src", ""))
            parts.append(f"line {line[1]}" if line else f"the input {port[1]}" if port else f"a constant {tied[1]}" if tied else one.strip())
        kinds = sorted(set(parts), key=lambda part: (part.startswith("line"), len(part), part))  # Yosys has no order of its own
        if len(kinds) == 1 and kinds[0].startswith("a constant"):
            continue  # the same value twice does no harm
        bits = set(module["netnames"][wire]["bits"][int(bit or 0):][:1]) if wire in module["netnames"] else set()
        names = [name for name, net in module["netnames"].items() if bits & set(net["bits"]) and not net["hide_name"]
                 and module["ports"].get(name, {}).get("direction") != "input"]  # they are joined with it
        target = " and ".join(names) or "the same wire"
        return (f"{' and '.join(kinds)} drive {target} at once" if len(kinds) > 1 else f"{kinds[0]} drives {target} more than once") + f". {ONE_SHOWN}"
    return ""


def simulated_in(log: str) -> str:
    """Names a function such as $time that the circuit uses. Yosys only notes that, and takes it for a wire of one bit."""
    call = re.search(r"Identifier `\\?(\$\w+)' is implicitly declared", log)
    return f"the circuit uses {call[1]}, which only a simulator has" if call else ""


def left_out(source: str) -> list[str]:
    """The macros for which a file has other code, which counts if a tool defines them. That code isn't tested."""
    code = uncommented(source)
    known = {"SYNTHESIS", "VERILATOR", *re.findall(r"`define\s+(\w+)", code)}  # Yosys defines the first one, and Verilator the second
    return sorted(set(re.findall(r"`(?:ifn?def|elsif)\s+(\w+)", code)) - known)


class Circuit:
    """The registers, memories and wires of a circuit, as definitions in AnTT.

    Every function has two arguments: s, the state before a clock edge, and i, the inputs at that time.
    """

    def __init__(self, source: str, name: str, clock: str):
        (self.module, self.verilog, files), self.clock = read(source, name), clock
        if problem := simulated_in(files["log"]):
            raise NetlistError(problem)
        ports = self.module["ports"]
        if clock not in ports:
            raise NetlistError(f"{clock} is not a port of {name}")
        self.inputs = [Port(port, len(p["bits"])) for port, p in ports.items() if p["direction"] == "input" and port != clock]
        self.outputs = [Port(port, len(p["bits"])) for port, p in ports.items() if p["direction"] == "output"]
        self.source: dict[int, tuple[str, int]] = {}  # each bit's signal, and its place there
        self.signals: dict[str, tuple[int, str]] = {}  # each signal's width, and its text
        self.registers, self.memories, self.wires, self.pending, self.unknowns = [], [], [], {}, 0
        self.names = {tuple(net["bits"]): own_name(net_name) for net_name, net in reversed(self.module["netnames"].items())
                      if not net["hide_name"]}
        self.places = {own_name(net_name): net_name.lstrip("\\") for net_name in self.module["netnames"]}
        for port in self.inputs:
            self._signal(f"i.{spelled(port.name)}", ports[port.name]["bits"])
        self._cells()
        self.next = [(name, self.word(bits) if len(bits) > 1 else self.flag(bits)) for name, bits in self.registers]
        self.written = [(name, self._writes(cell)) for name, cell in self.memories]
        self.shown = {port.name: self.word(b) if port.bits > 1 else self.flag(b)
                      for port in self.outputs for b in [ports[port.name]["bits"]]}
        self._tidy()

    def keeps(self, variable: str) -> bool:
        """Whether a variable that a clocked block sets is a register or a memory, and not only a step of a calculation."""
        cells = [(cell["type"], cell["connections"]) for cell in self.module["cells"].values()]
        registers = [ends["Q"] for kind, ends in cells if kind == "$dff"]
        registers += [ends["Y"] for kind, ends in cells  # what an asynchronous reset makes of a register
                      if kind == "$mux" and (ends["A"] in registers or ends["B"] in registers)]
        bits = {bit for register in registers for bit in register}
        names = [name for name, net in self.module["netnames"].items() if bits & set(net["bits"])]
        names += [cell["parameters"]["MEMID"] for _, cell in self.memories]
        return variable in {re.sub(r"\[.*", "", name.lstrip("\\").split(".")[-1]) for name in names}

    def inside(self, netlist: bool = False) -> dict[str, str]:
        """The registers that aren't outputs, and the words of the memories, with the place of each in the source.

        The netlist has no modules inside, so there control.count is one name, which Verilog writes with a backslash.
        """
        def place(name):
            return f"\\{name} " if netlist and not name.isidentifier() else name

        found, outputs = {}, {spelled(port.name) for port in self.outputs}
        for name, _ in self.registers:
            net = self.places.get(name.removesuffix("_held"), "")
            if name not in outputs and re.fullmatch(r"[\w.]+(\[\d+\])?", net):
                found[name] = place(net)
        for name, cell in self.memories:
            net, size = cell["parameters"]["MEMID"].lstrip("\\"), int(cell["parameters"]["SIZE"], 2)
            if size <= WORDS and re.fullmatch(r"[\w.]+", net):
                found |= {f"{name} {number}": f"{place(net)}[{number}]" for number in range(size)}
        return found

    # --- Signals -----------------------------------------------------------------------------------------

    def _signal(self, text: str, bits: list) -> None:
        self.signals[text] = (len(bits), text)
        for place, bit in enumerate(bits):
            self.source[bit] = (text, place)

    def _cells(self) -> None:
        """Registers and memories first: they are the state. The other cells are translated when something needs them."""
        for name, cell in self.module["cells"].items():
            kind, ends, options = cell["type"], cell["connections"], cell["parameters"]
            if kind == "$dff":
                if ends["CLK"] != self.module["ports"][self.clock]["bits"] or int(options["CLK_POLARITY"], 2) != 1:
                    raise NetlistError(f"a register isn't clocked by the rising edge of {self.clock}")
                register = self.names.get(tuple(ends["Q"])) or self._held(ends["Q"]) or f"register_{len(self.registers) + 1}"
                self.registers.append((register, ends["D"]))
                self._signal(f"s.{register}", ends["Q"])
            elif kind == "$mem_v2":
                if set(options["RD_CLK_ENABLE"]) != {"0"}:
                    raise NetlistError("a memory has a clocked read port that Yosys didn't take apart")
                self.memories.append((own_name(options["MEMID"]), cell))
                self._reads(own_name(options["MEMID"]), cell)
            elif kind in ("$check", "$assert", "$assume", "$cover", "$print", "$scopeinfo"):
                continue
            elif "Y" not in ends:
                raise NetlistError(f"there is no translation for the cell {kind}")
            else:
                for place, bit in enumerate(ends["Y"]):
                    self.pending[bit] = (cell, place)

    def _held(self, bits: list) -> str:
        """A name for a register with an asynchronous reset. Yosys gives its own name to the value after the reset."""
        for cell in self.module["cells"].values():
            if cell["type"] == "$mux" and bits in (cell["connections"]["A"], cell["connections"]["B"]):
                name = self.names.get(tuple(cell["connections"]["Y"]))
                if name:
                    return f"{name}_held"
        return ""

    def _reads(self, memory: str, cell: dict) -> None:
        width, ends = int(cell["parameters"]["WIDTH"], 2), cell["connections"]
        address = int(cell["parameters"]["ABITS"], 2)
        for port in range(int(cell["parameters"]["RD_PORTS"], 2)):
            for place, bit in enumerate(ends["RD_DATA"][port * width:(port + 1) * width]):
                self.pending[bit] = (("read", memory, cell, ends["RD_ADDR"][port * address:(port + 1) * address],
                                      ends["RD_DATA"][port * width:(port + 1) * width]), place)

    def _place(self, bit: int) -> tuple[str, int]:
        """The signal that a bit belongs to. A cell's output is translated the first time that it is needed."""
        if bit not in self.source:
            if bit not in self.pending:
                raise NetlistError("a wire has no driver")
            cell = self.pending[bit][0]
            read_port = isinstance(cell, tuple)
            bits = cell[4] if read_port else cell["connections"]["Y"]
            for one in bits:
                if self.pending.get(one) == "busy":
                    raise NetlistError("the circuit has a loop without a register")
            waiting = {one: self.pending[one] for one in bits}
            self.pending.update(dict.fromkeys(bits, "busy"))
            text = self._read(*cell[1:4], len(bits)) if read_port else self._cell(cell)
            self.pending.update(waiting)
            name = self.names.get(tuple(bits)) or f"{UNNAMED}{len(self.wires) + 1}"
            self.wires.append((name, len(bits), text))
            self._signal(f"({name} s i)", bits)
        return self.source[bit]

    def _tidy(self) -> None:
        """Puts a wire without a name of its own where it is used, unless that is in several places."""
        def everywhere(change):
            self.wires = [(name, width, change(text)) for name, width, text in self.wires]
            self.next = [(name, change(text)) for name, text in self.next]
            self.written = [(name, change(text)) for name, text in self.written]
            self.shown = {name: change(text) for name, text in self.shown.items()}

        for name, width, text in reversed(self.wires):
            call, uses = f"({name} s i)", []
            everywhere(lambda other: uses.append(other.count(call)) or other)
            if name.startswith(UNNAMED) and sum(uses) < 2:
                self.wires = [wire for wire in self.wires if wire[0] != name]
                everywhere(lambda other: other.replace(call, f"({text})"))
        for number, name in enumerate([name for name, _, _ in self.wires if name.startswith(UNNAMED)], 1):
            everywhere(lambda other: other.replace(f"({name} s i)", f"({UNNAMED}{number}. s i)"))
            self.wires = [(f"{UNNAMED}{number}." if wire[0] == name else wire[0], *wire[1:]) for wire in self.wires]
        everywhere(lambda other: re.sub(rf"({UNNAMED}\d+)\.", r"\1", other))
        self.wires = [(name.rstrip("."), width, text) for name, width, text in self.wires]

    def _unknown(self, bits: int) -> str:
        self.unknowns += 1
        return f"(i.unknown {self.unknowns} % {2 ** bits})"

    # --- Words and single bits ---------------------------------------------------------------------------

    def word(self, bits: list) -> str:
        """A number made of bits, the lowest first. Neighbors from one signal are taken together."""
        parts, at = [], 0
        while at < len(bits):
            end = at + 1
            if bits[at] in ("0", "1"):
                while end < len(bits) and bits[end] in ("0", "1"):
                    end += 1
                number = int("".join(reversed(bits[at:end])), 2)
                text = str(number * 2 ** at) if number else ""
            elif bits[at] == "x":
                while end < len(bits) and bits[end] == "x":
                    end += 1
                text = scaled(self._unknown(end - at), at)
            elif end < len(bits) and bits[end] == bits[at]:  # a sign that is copied into the higher bits
                while end < len(bits) and bits[end] == bits[at]:
                    end += 1
                text = f"{(2 ** (end - at) - 1) * 2 ** at} * bit {self.flag([bits[at]])}"
            else:
                signal, low = self._place(bits[at])
                while end < len(bits) and isinstance(bits[end], int) and self._place(bits[end]) == (signal, low + end - at):
                    end += 1
                text = scaled(self._slice(signal, low, low + end - at), at)
            if text:
                parts.append(text)
            at = end
        if len(parts) == 1 and (" " not in parts[0] or parts[0][0] + parts[0][-1] == "()"):
            return parts[0]
        return f"({' + '.join(parts)})" if parts else "0"

    def _slice(self, signal: str, low: int, high: int) -> str:
        width, text = self.signals[signal]
        if width == 1:
            return f"(bit {text})"
        if low:
            text = f"{text} / {2 ** low}"
        if high < width:
            text = f"{text} % {2 ** (high - low)}"
        return f"({text})" if low or high < width else text

    def flag(self, bits: list) -> str:
        """A Bool, which is true if any of the bits is 1."""
        if len(bits) > 1:
            if len(bits) < 9 and all(isinstance(bit, int) and self.signals[self._place(bit)[0]][0] == 1 for bit in bits):
                return "(" + " || ".join(self.flag([bit]) for bit in bits) + ")"
            return f"(not (eqb {self.word(bits)} 0))"
        if bits[0] in ("0", "1"):
            return "true" if bits[0] == "1" else "false"
        if bits[0] == "x":
            return f"(eqb {self._unknown(1)} 1)"
        signal, place = self._place(bits[0])
        return self.signals[signal][1] if self.signals[signal][0] == 1 else f"(eqb {self._slice(signal, place, place + 1)} 1)"

    def extended(self, cell: dict, end: str, width: int) -> list:
        """The bits of an operand, extended to a width by zeros or by its sign, or cut to it."""
        bits = cell["connections"][end]
        fill = bits[-1] if int(cell["parameters"].get(f"{end}_SIGNED", "0"), 2) else "0"
        return (bits + [fill] * (width - len(bits)))[:width]

    # --- Cells -------------------------------------------------------------------------------------------

    def _cell(self, cell: dict) -> str:
        """The output of an operator: a Bool if it has one bit, and otherwise a number that fits its width."""
        kind, ends, width = cell["type"], cell["connections"], len(cell["connections"]["Y"])
        limit = 2 ** width
        if kind == "$mux":
            show, chosen = self.word if width > 1 else self.flag, self.flag(ends["S"])
            if (ends["A"], ends["B"]) == (["0"], ["1"]):
                return chosen
            return f"if {chosen} then {show(ends['B'])} else {show(ends['A'])}"
        if kind in COMPARE:
            size = max(len(ends["A"]), len(ends["B"]))
            a, b = (self.extended(cell, end, size) for end in "AB")
            both = [self.word(a), self.word(b)]
            if int(cell["parameters"]["A_SIGNED"], 2) and kind not in ("$eq", "$ne"):  # moves the negative numbers down
                both = [f"(({one} + {2 ** (size - 1)}) % {2 ** size})" for one in both]
            return self._one(COMPARE[kind].format(*both), width)
        if kind in ("$logic_not", "$logic_and", "$logic_or", "$reduce_or", "$reduce_bool", "$reduce_and"):
            a = self.flag(ends["A"])
            if kind == "$logic_not":
                a = f"not {a}" if len(ends["A"]) == 1 or not a.startswith("(not ") else a[len("(not "):-1]
            elif kind in ("$logic_and", "$logic_or"):
                a = f"{a} {'&&' if kind == '$logic_and' else '||'} {self.flag(ends['B'])}"
            elif kind == "$reduce_and" and len(ends["A"]) > 1:
                a = f"eqb {self.word(ends['A'])} {2 ** len(ends['A']) - 1}"
            return self._one(a, width)
        a = self.extended(cell, "A", width)
        if kind == "$not":
            return f"{limit - 1} - {self.word(a)}" if width > 1 else f"not {self.flag(a)}"
        if kind == "$pos":
            return self.word(a) if width > 1 else self.flag(a)
        if kind == "$neg":
            return self._cut(f"{limit} - {self.word(a)}", width)
        if kind in ("$shl", "$shr", "$sshl", "$sshr"):
            if any(bit not in ("0", "1") for bit in ends["B"]):
                raise NetlistError("the circuit shifts by an amount that isn't constant")
            by = int("".join(reversed(ends["B"])), 2)
            size = max(width, len(ends["A"]))
            fill = ends["A"][-1] if kind == "$sshr" and int(cell["parameters"]["A_SIGNED"], 2) else "0"
            a = self.extended(cell, "A", size)
            a = (["0"] * by + a if "l" == kind[-1] else a[by:] + [fill] * by)[:width]
            return self.word(a) if width > 1 else self.flag(a)
        if "B" not in ends:
            raise NetlistError(f"there is no translation for the cell {kind}")
        b = self.extended(cell, "B", width)
        if kind in BITWISE or kind == "$xnor":
            if width == 1:
                a, b = self.flag(a), self.flag(b)
                return {"$and": f"{a} && {b}", "$or": f"{a} || {b}", "$xor": f"if {a} then not {b} else {b}",
                        "$xnor": f"if {a} then {b} else not {b}"}[kind]
            text = f"{BITWISE.get(kind, 'bit_xor')} {self.word(a)} {self.word(b)}"
            return text if kind in BITWISE else f"{limit - 1} - {text}"
        if kind == "$add":
            return self._cut(f"{self.word(a)} + {self.word(b)}", width)
        if kind == "$sub":
            return self._cut(f"{self.word(a)} + ({limit} - {self.word(b)})", width)
        if kind == "$mul":
            return self._cut(f"{self.word(a)} * {self.word(b)}", width)
        raise NetlistError(f"there is no translation for the cell {kind}")

    @staticmethod
    def _one(text: str, width: int) -> str:
        """A Bool, or the number that it stands for if the cell's output is wider than one bit."""
        return text if width == 1 else f"bit ({text})"

    @staticmethod
    def _cut(text: str, width: int) -> str:
        return f"({text}) % {2 ** width}" if width > 1 else f"eqb (({text}) % 2) 1"

    def _read(self, memory: str, cell: dict, address: list, width: int) -> str:
        """What a memory shows at an address. An address that it doesn't have gives an unknown word."""
        at, size = self.word(address), int(cell["parameters"]["SIZE"], 2)
        if int(cell["parameters"]["OFFSET"], 2):
            raise NetlistError(f"the first address of {memory} isn't 0")
        text = f"s.{memory} {at}"
        if size < 2 ** len(address):
            text = f"if ltb {at} {size} then {text} else {self._unknown(width)}"
        return text if width > 1 else f"eqb ({text}) 1"

    def _writes(self, cell: dict) -> str:
        """A memory after the clock edge, at the address `at`. A later port of the netlist wins over an earlier one."""
        width, abits = (int(cell["parameters"][name], 2) for name in ("WIDTH", "ABITS"))
        ends, text = cell["connections"], f"s.{own_name(cell['parameters']['MEMID'])} at"
        clocked, rising = cell["parameters"]["WR_CLK_ENABLE"], cell["parameters"]["WR_CLK_POLARITY"]
        ports, wins = int(cell["parameters"]["WR_PORTS"], 2), cell["parameters"]["WR_PRIORITY_MASK"][::-1]
        for port in range(ports):
            if "0" in wins[port * ports:port * ports + port]:
                raise NetlistError("a memory is written in several always blocks, and it is open which one is last")
            enable = ends["WR_EN"][port * width:(port + 1) * width]
            if len(set(enable)) > 1:
                raise NetlistError("a memory is written in parts of a word")
            if (clocked[-1 - port] != "1" or rising[-1 - port] != "1"
                    or [ends["WR_CLK"][port]] != self.module["ports"][self.clock]["bits"]):
                raise NetlistError(f"a memory isn't written at the rising edge of {self.clock}")
            enable, address, data = (self._when(enable[:1], bits) for bits in (
                enable[:1], ends["WR_ADDR"][port * abits:(port + 1) * abits], ends["WR_DATA"][port * width:(port + 1) * width]))
            word = self.word(data) if width > 1 else f"(bit {self.flag(data)})"
            text = f"if {self.flag(enable)} && eqb at {self.word(address)} then {word} else {text}"
        return text

    def _when(self, enable: list, bits: list) -> list:
        """The bits behind a multiplexer that has them whenever the write is enabled. What else it has isn't written."""
        def behind(one):
            cell = self.pending.get(one[0], ({},))[0] if isinstance(one[0], int) else {}
            same = isinstance(cell, dict) and cell.get("type") == "$mux" and cell["connections"]["Y"] == one
            return cell["connections"] if same else None
        gate = behind(enable)
        if gate and gate["A"] == ["0"] and gate["B"] == ["1"]:
            enable = gate["S"]
        if bits == enable or gate and bits == gate["Y"]:
            return enable
        data = behind(bits)
        return data["B"] if data and data["S"] == enable else bits

    # --- The module --------------------------------------------------------------------------------------

    def text(self) -> str:
        """The definitions, without the lines that bring in the library."""
        def kind(width):
            return "Bool" if width == 1 else "ℕ"

        memories = [f"  pub {name} : ℕ → ℕ" for name, _ in self.memories]
        registers = [f"  pub {name} : {kind(len(bits))}" for name, bits in self.registers]
        inputs = [f"  pub {spelled(port.name)} : {kind(port.bits)}" for port in self.inputs]
        unknown = ["  pub unknown : ℕ → ℕ"] if self.unknowns else []
        lines = ["pub record State : Type 0 where", *memories, *registers, "",
                 "pub record Inputs : Type 0 where", *inputs, *unknown, ""]
        for name, width, text in self.wires:
            lines += [f"unfoldable pub {name} : State → Inputs → {kind(width)}", f"{name} s i = {text}", ""]
        fields = [f"{name} = λ at. {text}" for name, text in self.written] + [f"{name} = {text}" for name, text in self.next]
        lines += ["unfoldable pub next : State → Inputs → State", "next s i = record {", ";\n".join(f"  {f}" for f in fields) + " }"]
        return "\n".join(lines) + "\n"


def own_name(name: str) -> str:
    """What a wire or a register of the source is called in AnTT. Yosys joins the names of nested modules with dots."""
    return spelled(re.sub(r"[^\w-]", "_", name.lstrip("\\")))


def scaled(text: str, place: int) -> str:
    return f"{text} * {2 ** place}" if place else text
