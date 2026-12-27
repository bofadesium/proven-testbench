"""Checks everything again: AnTT checks the proof and judges the march tests, and Verilator runs them on the circuit with
planted faults. No model is called.

    python3 check.py                        the tests from the literature, and those that Nemotron designed
    python3 check.py "up(w0) up(r0,w1)"     your own test
"""
import argparse
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import simulate
from march import KINDS, KNOWN, NEMOTRON, SETS, STARTS, March, parse
from prover import Verdict, check_proof, judge

HERE = Path(__file__).resolve().parent


def table(tests: dict[str, March], verdicts: dict[str, Verdict]) -> str:
    """For each kind of fault: how many of its variants each test catches in every case."""
    head = ["Fault", *(f"{name} ({test.steps})" for name, test in tests.items())]
    rows = [["memory without a fault", *("passes" if verdicts[name].fair else "FAILS" for name in tests)]]
    for kind in KINDS:
        mine = [fault for fault in SETS["full"] if fault.kind == kind]
        cells = []
        for name in tests:
            caught = sum(all(verdicts[name].noticed[fault.name]) for fault in mine)
            cells.append("all" if caught == len(mine) else "-" if not caught else f"{caught} of {len(mine)}")
        rows.append([f"{kind.number:2} {kind.name}", *cells])
    widths = [max(len(row[i]) for row in [head, *rows]) for i in range(len(head))]
    return "\n".join("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in [head, *rows])


def write_board(tests: list[tuple[March, Verdict]]) -> None:
    """The two tests of board/march_board.sv, and what AnTT has proven about them."""
    steps = "".join(f"{word:02x}\n" for test, _ in tests for word in test.words() + [0] * (32 - test.steps))
    (HERE / "board" / "steps.hex").write_text(steps)
    (HERE / "board" / "proven.key").write_text("".join(f"{entry}\n" for _, verdict in tests for entry in simulate.key(verdict)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("test", nargs="?", help="a march test, instead of the ones that are here")
    chosen = parser.parse_args()
    print(f"AnTT accepts the general proof: {check_proof()} definitions and proofs, for a memory of any size\n")

    tests = {"yours": parse(chosen.test)} if chosen.test else {name: parse(text) for name, text in (KNOWN | NEMOTRON).items()}
    for name, test in tests.items():
        print(f"{name}: {test}")
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        verdicts = dict(zip(tests, pool.map(judge, tests.values())))
    print(f"\nWhat AnTT has proven. In brackets: the steps for each address.\n{table(tests, verdicts)}\n")

    with tempfile.TemporaryDirectory() as small, tempfile.TemporaryDirectory() as large, ThreadPoolExecutor(os.cpu_count()) as pool:
        programs = [(simulate.build(4, Path(small)), 0), (simulate.build(12, Path(large)), 3)]
        jobs = [(name, program, pairs) for program, pairs in programs for name in tests]
        results = pool.map(lambda job: simulate.run(job[1], tests[job[0]], verdicts[job[0]], job[2])[:2], jobs)
        for (name, _, pairs), (runs, wrong) in zip(jobs, results):
            size = "4,096 cells, random places" if pairs else "16 cells, every place"
            print(f"{name}, {size}: {runs:,} simulated runs, "
                  f"{f'{wrong:,} DIFFER from the proof' if wrong else 'all as proven'}", flush=True)

    if not chosen.test:
        write_board([(tests[name], verdicts[name]) for name in ("MATS+", "Nemotron, full")])
        for name in NEMOTRON:
            (HERE / "proven").mkdir(exist_ok=True)
            (HERE / "proven" / f"nemotron_{name.split()[-1]}.antt").write_text(verdicts[name].theorems)


if __name__ == "__main__":
    main()
