"""Asks AnTT, the proof checker of Anthropic's Rattle language, which faults a march test catches.

First AnTT works out the answers from two cells, as proof/src/Decide.antt has it. Then each answer becomes a theorem about a
memory of any size, and AnTT has to accept them all. So nothing here depends on how this program reads AnTT's output.
"""
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from march import BIT, FAULTS, STARTS, Fault, March

HERE = Path(__file__).resolve().parent
ANTT = Path(os.environ.get("ANTT_HOME", HERE.parent / "testbench-agent" / "tools" / "antt")).expanduser().resolve()
NAMES = f"""from ram.Contract use Sweep, down, r, up, w,
    {', '.join(sorted({fault.kind.name for fault in FAULTS}))}
from std.List use List, [], ◌∷◌
"""
QUESTION = NAMES + """from ram.Decide use fair, noticed
from std.Bool use Bool, false, true
"""
THEOREMS = NAMES + """from ram.Contract use Catches, Overlooks, Passes, healthy
from ram.Proof use catches_right, overlooks_right, passes_right
from std.Bool use false, true
from std.Path use refl
"""


@dataclass
class Verdict:
    fair: bool  # whether a memory without a fault passes
    noticed: dict[str, list[bool]]  # for each fault: whether a read comes out wrong, for each of STARTS
    theorems: str  # the AnTT module that says so, for any size

    def missed(self, faults=FAULTS) -> list[str]:
        return [fault.name for fault in faults if not all(self.noticed[fault.name])]


def antt(folder: Path, *arguments: str) -> str:
    done = subprocess.run([ANTT / "antt", *arguments], cwd=folder, capture_output=True, text=True, timeout=300,
                          env={**os.environ, "ANTT_CACHE_DIR": str(folder / "cache")})
    if done.returncode:
        raise RuntimeError(f"antt {' '.join(arguments)} refused:\n{(done.stdout + done.stderr)[-4000:]}")
    return done.stdout + done.stderr


def project(folder: Path) -> Path:
    if not (ANTT / "antt").is_file():
        raise SystemExit(f"There is no proof checker at {ANTT / 'antt'}. The README says how to get it.")
    shutil.copytree(HERE / "proof", folder)
    (folder / "lib").symlink_to(ANTT / "lib")
    return folder


def check_proof() -> int:
    """Has AnTT check the general proof from its source, and returns how many definitions and proofs it has accepted."""
    with tempfile.TemporaryDirectory() as scratch:
        said = antt(project(Path(scratch) / "proof"), "check", "--no-cache", "src")
    admitted = re.search(r"(\d+) declaration\(s\) admitted, 0 not", said)
    if not admitted:
        raise RuntimeError(f"AnTT's verdict can't be read:\n{said[-2000:]}")
    return int(admitted[1])


def start_name(start) -> str:
    lower, a, v = start
    return f"{'lower' if lower else 'higher'}-{a}{v}"


def theorems(test: March, fair: bool, noticed: dict[str, list[bool]]) -> str:
    """What was found, as claims about a memory of any size, each with its proof."""
    parts = [f"-- {test}\n{THEOREMS}\nabbrev test : List Sweep\ntest = {test.antt()}\n"]
    if fair:
        parts.append("good_memory_passes : Passes test healthy\ngood_memory_passes = passes_right test healthy refl\n")
    for fault in FAULTS:
        if all(noticed[fault.name]):
            parts.append(f"catches-{fault.name} : Catches test ({fault.antt()})\n"
                         f"catches-{fault.name} = catches_right test ({fault.antt()}) refl\n")
        elif fair:
            for start, seen in zip(STARTS, noticed[fault.name]):
                if not seen:
                    name, bits = f"overlooks-{fault.name}-{start_name(start)}", " ".join(BIT[bit] for bit in start)
                    parts.append(f"{name} : Overlooks test ({fault.antt()}) {bits}\n"
                                 f"{name} = overlooks_right test ({fault.antt()}) {bits} refl refl\n")
    return "\n".join(parts)


def trace(test: March, fault: Fault, start) -> list[tuple[str, str, int, int, bool]]:
    """What the steps at the two cells do, in their order: which cell, the step, the bits that the aggressor and the victim hold
    afterwards, and whether the read was wrong."""
    lower, a, v = start
    done = []
    for way, steps in test.sweeps:
        first, second = ("aggressor", "victim") if lower == (way == "up") else ("victim", "aggressor")
        done += [(who, step) for who in (first, second) for step in steps]
    lines = ["state-0 : Cell × Cell", f"state-0 = (({BIT[a]}, false), ({BIT[v]}, false))"]
    for number, (who, step) in enumerate(done, 1):
        # the marks of the reads before are cleared, so that each state shows the mark of its own step
        lines += [f"abbrev state-{number} : Cell × Cell",
                  f"state-{number} = fault_step ({fault.antt()}) {who} ({step[0]} {BIT[int(step[1])]}) (clear state-{number - 1})"]
    row = "".join(f"state-{i}.0.0 ∷ state-{i}.1.0 ∷ (state-{i}.0.1 || state-{i}.1.1) ∷ " for i in range(1, len(done) + 1))
    text = (f"{NAMES}from ram.Contract use Cell, aggressor, fault_step, victim\nfrom std.Bool use Bool, false, true, ◌||◌\n\n"
            "abbrev clear : Cell × Cell → Cell × Cell\nclear pair = ((pair.0.0, false), (pair.1.0, false))\n\nabbrev "
            + "\n".join(lines) + f"\n\nanswers : List Bool\nanswers = {row}[]\n")
    found = ask(text)
    return [(who, step, int(found[3 * i]), int(found[3 * i + 1]), found[3 * i + 2]) for i, (who, step) in enumerate(done)]


def ask(text: str) -> list[bool]:
    """Has AnTT work out the list `answers` of a module."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = project(Path(scratch) / "proof")
        library = folder / "src" / "Lib.antt"
        library.write_text(library.read_text() + "pub mod Ask\n")
        (folder / "src" / "Ask.antt").write_text(text)
        return [word == "true" for word in re.findall(r"\b(true|false)\b", antt(folder, "nf", "--whole", "src/Ask.antt", "answers"))]


def judge(test: March) -> Verdict:
    rows = "".join(f"noticed test ({fault.antt()}) {' '.join(BIT[bit] for bit in start)} ∷ " for fault in FAULTS for start in STARTS)
    found = ask(f"{QUESTION}\ntest : List Sweep\ntest = {test.antt()}\n\nanswers : List Bool\nanswers = fair test ∷ {rows}[]\n")
    if len(found) != 1 + len(FAULTS) * len(STARTS):
        raise RuntimeError(f"AnTT gave {len(found)} answers")
    noticed = {fault.name: found[1 + 8 * i:9 + 8 * i] for i, fault in enumerate(FAULTS)}
    text = theorems(test, found[0], noticed)
    accept(text)
    return Verdict(found[0], noticed, text)


def accept(text: str) -> None:
    """Has AnTT check a module of theorems. Raises RuntimeError if it refuses one."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = project(Path(scratch) / "proof")
        library = folder / "src" / "Lib.antt"
        library.write_text(library.read_text() + "pub mod Theorems\n")
        (folder / "src" / "Theorems.antt").write_text(text)
        antt(folder, "check", "src")
