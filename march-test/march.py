"""March tests and faults: how they are written, in AnTT and in the test memory of the circuit."""
import re
from dataclasses import dataclass
from functools import cached_property
from itertools import product

# A test is written as in "up(w0) up(r0,w1) down(r1,w0)". From the literature, to compare with:
KNOWN = {
    "MATS+": "up(w0) up(r0,w1) down(r1,w0)",
    "MATS++": "up(w0) up(r0,w1) down(r1,w0,r0)",
    "March X": "up(w0) up(r0,w1) down(r1,w0) up(r0)",
    "March Y": "up(w0) up(r0,w1,r1) down(r1,w0,r0) up(r0)",
    "March C-": "up(w0) up(r0,w1) up(r1,w0) down(r0,w1) down(r1,w0) up(r0)",
    "March SS": "up(w0) up(r0,r0,w0,r0,w1) up(r1,r1,w1,r1,w0) down(r0,r0,w0,r0,w1) down(r1,r1,w1,r1,w0) up(r0)",
}

# The best ones that Nemotron designed: see nemotron_basic.json and nemotron_full.json
NEMOTRON = {
    "Nemotron, basic": "up(w0) up(r0,w1) down(r1,w0) down(r0,w1) up(r1,w0) down(r0)",
    "Nemotron, full": "up(w0) up(r0,w0,r0,w1,r1) down(r1,w1,r1,w0,r0) down(r0,w0,r0,w1,r1) up(r1,w1,r1,w0,r0) up(r0)",
}


MOST_STEPS = 32  # the circuit has room for this many


@dataclass(frozen=True)
class March:
    sweeps: tuple[tuple[str, tuple[str, ...]], ...]  # such as (("up", ("w0",)), ("up", ("r0", "w1")))

    @property
    def steps(self) -> int:
        """How often the test goes to each address."""
        return sum(len(steps) for _, steps in self.sweeps)

    def __str__(self) -> str:
        return " ".join(f"{way}({','.join(steps)})" for way, steps in self.sweeps)

    def antt(self) -> str:
        return "".join(f"{way} ({''.join(f'{step[0]} {BIT[int(step[1])]} ∷ ' for step in steps)}[]) ∷ "
                       for way, steps in self.sweeps) + "[]"

    def words(self) -> list[int]:
        """The test for rtl/march_engine.sv, which explains the bits."""
        words = []
        for way, steps in self.sweeps:
            words += [4 * (way == "down") + 2 * (step[0] == "w") + int(step[1]) for step in steps]
            words[-1] |= 8
        words[-1] |= 16
        return words


def parse(text: str) -> March:
    """Reads a test, or raises ValueError."""
    compact = re.sub(r"[\s;]+", "", text)
    if not re.fullmatch(r"((up|down)\([rw][01](,[rw][01])*\))+", compact):
        raise ValueError(f"not a march test: {text[:200]}")
    return March(tuple((way, tuple(steps.split(","))) for way, steps in re.findall(r"(up|down)\(([^)]*)\)", compact)))


BIT = ("false", "true")


@dataclass(frozen=True)
class Kind:
    """A kind of fault. Its number and the use of d and x are those of rtl/faulty_ram.sv."""
    number: int
    name: str  # in proof/src/Contract.antt
    title: str
    uses: str  # which of d and x it has, in the order of the arguments in AnTT
    text: str


@dataclass(frozen=True)
class Fault:
    kind: Kind
    d: int = 0
    x: int = 0

    @cached_property
    def bits(self) -> list[int]:
        return [getattr(self, letter) for letter in self.kind.uses]

    @property
    def name(self) -> str:
        return "-".join([self.kind.name, *map(str, self.bits)])

    def antt(self) -> str:
        return " ".join([self.kind.name, *(BIT[bit] for bit in self.bits)])

    def text(self) -> str:
        return self.kind.text.format(d=self.d, x=self.x, not_d=1 - self.d, not_x=1 - self.x)


KINDS = [
    Kind(1, "stuck_at", "Stuck cell", "x", "the victim always holds {x}"),
    Kind(2, "no_change_to", "Cell that can't change", "x", "writing {x} to the victim while it holds {not_x} leaves it at {not_x}"),
    Kind(3, "wrong_cell", "Address reaches the wrong cell", "",
         "every read and write at the aggressor's address goes to the victim's cell instead"),
    Kind(4, "both_cells_and", "Address reaches two cells, AND", "",
         "a write at the aggressor's address writes both cells, and a read there returns the AND of both"),
    Kind(5, "both_cells_or", "Address reaches two cells, OR", "",
         "a write at the aggressor's address writes both cells, and a read there returns the OR of both"),
    Kind(6, "change_flips", "A change next door flips it", "d",
         "when a write changes the aggressor from {not_d} to {d}, the victim flips"),
    Kind(7, "change_sets", "A change next door sets it", "dx",
         "when a write changes the aggressor from {not_d} to {d}, the victim becomes {x}"),
    Kind(8, "held_while", "Held by the state next door", "dx", "as long as the aggressor holds {d}, the victim holds {x}"),
    Kind(9, "read_flips", "Read flips it, wrong bit out", "x",
         "a read of the victim while it holds {x} flips it, and returns the new, wrong bit"),
    Kind(10, "read_flips_later", "Read flips it, right bit out", "x",
         "a read of the victim while it holds {x} flips it, but still returns the old, right bit"),
    Kind(11, "read_wrong", "Read returns the wrong bit", "x",
         "a read of the victim while it holds {x} returns {not_x}, and the cell keeps {x}"),
    Kind(12, "rewrite_flips", "Writing the same bit flips it", "x",
         "writing {x} to the victim while it already holds {x} flips it to {not_x}"),
    Kind(13, "read_sets", "A read next door sets it", "dx",
         "a read of the aggressor while it holds {d} makes the victim {x}"),
    Kind(14, "rewrite_sets", "Writing the same bit next door sets it", "dx",
         "writing {d} to the aggressor while it already holds {d} makes the victim {x}"),
]
FAULTS = [Fault(kind, **dict(zip(kind.uses, bits))) for kind in KINDS for bits in product((0, 1), repeat=len(kind.uses))]
SETS = {"basic": [fault for fault in FAULTS if fault.kind.number <= 8], "full": FAULTS}

# Where the two cells are and what they hold at power-up: (is the aggressor at the lower address, its bit, the victim's bit)
STARTS = list(product((0, 1), repeat=3))
