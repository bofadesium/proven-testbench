"""Measures what the agent finds on circuits with planted bugs.

For a circuit with a table, it compares the proven answer key with ordinary keys that Nemotron writes. For a circuit with
memory, it counts what the random test finds, and what Nemotron makes of the versions that pass that test.
"""
import argparse
import json
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import antt
from agent import load_contract
from bugs import versions_of
from invariant import Induction, find_facts
from netlist import Circuit
from plain_key import NoKey, write_key
from rules import read_ports
from sequences import Tester
from simulate import responses
from token_factory import MODEL, Nemotron
from write_model import check

HERE = Path(__file__).resolve().parent


@dataclass
class Score:
    """How one answer key does on a correct circuit and on versions of it with a bug."""
    wrong_entries: int
    false_alarm: bool  # it reports the correct circuit
    missed: list[str]  # the bugs that it never reports on an input where the circuit is really wrong


def score(key: list[int], good: list[str], buggy: dict[str, list[str]]) -> Score:
    """The correct circuit's outputs are the truth here."""
    expected = [f"{entry:0{len(good[0])}b}" for entry in key]
    missed = [name for name, outputs in buggy.items()
              if not any(got != right and got != wanted for got, right, wanted in zip(outputs, good, expected))]
    wrong = sum(wanted != right for wanted, right in zip(expected, good))
    return Score(wrong, wrong > 0, missed)


def proven_key(folder: Path, source: str) -> list[int]:
    """Checks the saved model against the approved contract, and works it out for every input."""
    contract = load_contract(folder / "contract.json", source)
    verdict = check(contract, (folder / "model.antt").read_text())
    if not verdict.proven:
        raise ValueError(f"{folder.name}: the saved model has no proof\n{verdict.output}")
    return antt.answer_key(contract)


def compare(folder: Path, runs: int) -> dict:
    """Scores the proven key, some ordinary ones, and the vote of the ordinary ones, for the circuit in a folder."""
    circuit = folder / f"{folder.name}.sv"
    name, inputs, outputs = read_ports(circuit.read_text())
    source, versions = versions_of(folder)
    good, *rest = responses(name, inputs, outputs, [source, *versions.values()])
    buggy = dict(zip(versions, rest))
    for bug, answers in buggy.items():
        if answers == good:
            raise ValueError(f"{name}: the bug {bug!r} changes nothing")

    def ordinary(_) -> tuple[list[int] | None, dict]:
        model = Nemotron()
        try:
            key, program = write_key(model, circuit, folder / "table.png")
            return key, {"score": asdict(score(key, good, buggy)), "program": program, "cost": model.spent}
        except NoKey as error:
            return None, {"error": str(error), "cost": model.spent}

    with ThreadPoolExecutor(max(runs, 1)) as pool:
        answers = list(pool.map(ordinary, range(runs)))
    keys = [key for key, _ in answers if key]
    vote = [Counter(entries).most_common(1)[0][0] for entries in zip(*keys)]
    return {"circuit": name, "model": MODEL, "bugs": list(buggy),
            "proven": asdict(score(proven_key(folder, circuit.read_text()), good, buggy)),
            "ordinary": [record for _, record in answers], "vote": asdict(score(vote, good, buggy)) if vote else None}


def converse(job: tuple[Path, str]) -> dict:
    """Has Nemotron prove a circuit with memory right or wrong. Every process has a build folder of its own."""
    folder, source = job
    contract = load_contract(folder / "contract.json", source)
    circuit = Circuit(source, contract.name, contract.clock)
    with tempfile.TemporaryDirectory() as build, Tester(contract, source, circuit.inside()) as tester:
        antt.BUILD = Path(build)
        return find_facts(Nemotron(), Induction(contract, circuit), source, tester).to_json()


def compare_sequences(folder: Path, runs: int) -> dict:
    """Runs the random test on every version of a circuit with memory, and asks Nemotron about those that pass."""
    source, buggy = versions_of(folder)
    contract, versions = load_contract(folder / "contract.json", source), {"correct": source} | buggy
    steps = {}
    for name, text in versions.items():
        with Tester(contract, text) as tester:
            failure = tester.test().failure
            steps[name] = failure and len(failure.steps)
    passed = [name for name in versions if not steps[name]]
    with ProcessPoolExecutor(4) as pool:
        answers = list(pool.map(converse, [(folder, versions[name]) for name in passed for _ in range(runs)]))
    return {"circuit": contract.name, "model": MODEL, "steps": steps,
            "conversations": {name: answers[number * runs:(number + 1) * runs] for number, name in enumerate(passed)}}


def summary_of_sequences(results: list[dict]) -> str:
    def line(result):
        bugs = [name for name in result["steps"] if name != "correct"]
        found = [name for name in bugs if result["steps"][name]]
        answers = {name: [bool(run["failure"]) for run in runs] for name, runs in result["conversations"].items()}
        others = "; ".join(f"{name}: {sum(answers[name])} of {len(answers[name])} runs" for name in bugs if name in answers)
        proofs = [run["proven"] for run in result["conversations"].get("correct", [])]
        costs = [run["cost_usd"] for runs in result["conversations"].values() for run in runs]
        return (f"| {result['circuit']} | {len(bugs)} | {len(found)}, in {min(result['steps'][name] for name in found)} to "
                f"{max(result['steps'][name] for name in found)} steps | {others or 'none left'} | {sum(proofs)} of {len(proofs)} runs | "
                f"${sum(costs) / max(len(costs), 1):.3f} |")

    return "\n".join(["| Circuit | Bugs | Found by the random test | Found by Nemotron | Proof of the correct circuit | "
                      "Cost of a run |", "|---|---|---|---|---|---|", *map(line, results)])


def summary(results: list[dict]) -> str:
    """One line for each circuit. A key counts as wrong if any of its entries is."""
    def line(result):
        bugs, scores = len(result["bugs"]), [run["score"] for run in result["ordinary"] if "score" in run]
        vote = result["vote"]
        return (f"| {result['circuit']} | {bugs} | {bugs - len(result['proven']['missed'])}, "
                f"{'with a' if result['proven']['false_alarm'] else 'no'} false alarm | "
                f"{sum(s['wrong_entries'] > 0 for s in scores)} of {len(result['ordinary'])} | "
                f"{sum(len(s['missed']) for s in scores)} of {bugs * len(scores)} | "
                f"{'no keys' if not vote else 'right' if not vote['wrong_entries'] else 'wrong'} |")

    return "\n".join(["| Circuit | Bugs | Found with the proven key | Ordinary keys that are wrong | Bugs they miss | "
                      "Vote of the ordinary keys |", "|---|---|---|---|---|---|", *map(line, results)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", nargs="*", help="folders in designs/, all of them if none is given")
    parser.add_argument("--runs", type=int, default=5, help="how many ordinary keys, or conversations about a circuit, to ask for")
    args = parser.parse_args()
    folders = [HERE / "designs" / name for name in args.designs] or sorted(path.parent for path in (HERE / "designs").glob("*/bugs.json"))
    with_table = [folder for folder in folders if (folder / "table.png").exists()]
    (HERE / "results").mkdir(exist_ok=True)
    if with_table:
        with ThreadPoolExecutor(3) as pool:  # each one builds a simulation, which takes a processor core and memory
            results = list(pool.map(lambda folder: compare(folder, args.runs), with_table))
        (HERE / "results/compare.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")
        print(summary(results))
    with_memory = [folder for folder in folders if folder not in with_table]
    if with_memory:
        results = [compare_sequences(folder, args.runs) for folder in with_memory]
        (HERE / "results/compare_sequences.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")
        print(summary_of_sequences(results))


if __name__ == "__main__":
    main()
