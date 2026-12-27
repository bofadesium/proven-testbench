"""Has NVIDIA Nemotron 3.5 Super VL design march tests, and AnTT prove which faults they catch.

    python3 ask_nemotron.py basic --runs 5
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "testbench-agent"))
from march import SETS, STARTS, Fault, March, parse  # noqa: E402
from prover import Verdict, judge, trace  # noqa: E402
from token_factory import MODEL, Nemotron  # noqa: E402

TRIES = 15    # answers in a run until it gives up
SHORTER = 6   # answers after the first proven test, to find a shorter one
MOST_STEPS = 32  # the circuit has room for this many

TASK = """Design a march test for a memory whose cells hold one bit each.

A march test is a list of sweeps. A sweep goes through every address, either up from address 0 or down from the last one. At
each address it does all of its steps, before it goes on to the next address. The steps are:
  w0, w1   write that bit
  r0, r1   read, and expect that bit. If the memory returns the other one, the test has caught a fault.

Write a test like this: up(w0) up(r0,w1) down(r1,w0)

The memory has at most one fault. It concerns two cells, the aggressor and the victim. They can be at any two different
addresses, in either order. All cells can hold any bits before the test. These are the possible faults:
{faults}

The test has to catch every one of these faults, for every place of the two cells and all bits before the test. A memory
without a fault has to pass, so never expect a bit that the test hasn't written. Use as few steps as you can, and at most
{most}. The count of a test is the number of its steps, as each address goes through all of them: the example has 5.

Think about each fault: what makes it happen, and which read notices it before a write hides it.
{so_far}End your answer with one line that starts with TEST: and has only the test."""


def answer(text: str) -> March:
    lines = re.findall(r"TEST:\**\s*(.+)", text)
    if not lines:
        raise ValueError("there is no line that starts with TEST:")
    test = parse(lines[-1].strip(" *`."))
    if test.steps > MOST_STEPS:
        raise ValueError(f"the test has {test.steps} steps, and {MOST_STEPS} is the most")
    return test


def happenings(test: March, fault: Fault, start: tuple[int, int, int]) -> str:
    """What a fault does during a test that overlooks it, as AnTT works it out."""
    lower, a, v = start
    lines = [f"  {who} {step}: aggressor holds {bit_a}, victim holds {bit_v}" for who, step, bit_a, bit_v, _ in trace(test, fault, start)]
    return (f"The aggressor is at the {'lower' if lower else 'higher'} address. Before the test it holds {a} and the victim {v}. "
            f"These are the steps at the two cells in their order, and what the cells hold after each:\n" + "\n".join(lines))


def report(test: March, verdict: Verdict, faults: list[Fault]) -> str:
    """What a proof checker has found out about the best test so far."""
    missed = [fault for fault in faults if not all(verdict.noticed[fault.name])]
    listed = "\n".join(f"- {fault.text()}" for fault in missed)
    example = missed[0]
    start = STARTS[verdict.noticed[example.name].index(False)]
    return (f"\nThe best test so far has {test.steps} steps:\n{test}\nA proof checker has shown that it catches "
            f"{len(faults) - len(missed)} of the {len(faults)} faults, and can overlook these:\n{listed}\n\n"
            f"An example, for the first of them. {happenings(test, example, start)}\nNo read returned a wrong bit.\n\n"
            "Change this test so that it catches more, and still catches the others.\n")


def shorten(test: March, faults: list[Fault]) -> str:
    return (f"\nThis test has {test.steps} steps:\n{test}\nA proof checker has shown that it catches all {len(faults)} faults. "
            "Find a shorter one that still does. Look for steps that no fault needs, and for sweeps that can do the work of "
            "two.\n")


def design(goal: str, number: int) -> dict:
    """Each request has the best test so far and what is wrong with it, and one line for each other test that was tried since."""
    faults, model, began, tries = SETS[goal], Nemotron(), time.time(), []
    listed = "\n".join(f"{i}. {fault.text()[0].upper()}{fault.text()[1:]}." for i, fault in enumerate(faults, 1))
    best, so_far, since, solved, first = None, "", [], None, None
    while len(tries) < (first + SHORTER if first else TRIES):
        others = "Tried since then, and not better:\n" + "\n".join(since) + "\n\n" if since else ""
        reply = model.ask([{"role": "user", "content": TASK.format(faults=listed, most=MOST_STEPS, so_far=so_far + others)}])
        entry = {"answer": reply.text[-1500:]}
        try:
            test = answer(reply.text)
            verdict = judge(test)
            missed = verdict.missed(faults)
            entry |= {"test": str(test), "steps": test.steps, "fair": verdict.fair, "missed": missed}
            if not verdict.fair:
                since.append(f"- {test}: a memory without a fault fails it, because a read expects a bit that isn't there")
            elif not missed and (solved is None or test.steps < solved.steps):
                solved, since, so_far = test, [], shorten(test, faults)
                first = first or len(tries) + 1
            elif not solved and (best is None or len(missed) < best):
                best, since, so_far = len(missed), [], report(test, verdict, faults)
            else:
                since.append(f"- {test}: {test.steps} steps, catches {len(faults) - len(missed)}")
        except ValueError as problem:
            entry["problem"] = str(problem)
            since.append(f"- an answer that can't be used: {problem}")
        tries.append(entry)
    found = f"answer {first} is proven, and the shortest one has {solved.steps} steps: {solved}" if solved else "no proven test"
    print(f"run {number}: {found}. ${model.spent:.3f}, {time.time() - began:.0f} s", flush=True)
    return {"solved": str(solved) if solved else None, "steps": solved.steps if solved else None, "first_proven_answer": first,
            "cost": round(model.spent, 4), "tries": tries}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("goal", choices=SETS, help="basic: kinds 1 to 8 of march.py. full: all 14 kinds")
    parser.add_argument("--runs", type=int, default=5)
    chosen = parser.parse_args()
    with ThreadPoolExecutor(5) as pool:
        runs = list(pool.map(lambda number: design(chosen.goal, number), range(1, chosen.runs + 1)))
    target = HERE / f"nemotron_{chosen.goal}.json"
    target.write_text(json.dumps({"model": MODEL, "runs": runs}, indent=1) + "\n")
    solved = [run for run in runs if run["solved"]]
    print(f"{len(solved)} of {len(runs)} runs ended with a proven test, for ${sum(run['cost'] for run in runs):.3f}. "
          f"Every answer is in {target.name}")
