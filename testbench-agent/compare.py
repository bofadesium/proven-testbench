"""Compares answer keys on circuits with planted bugs: the proven key against ordinary keys that Nemotron writes."""
import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import antt
from agent import load_contract
from bugs import versions_of
from plain_key import NoKey, write_key
from rules import read_ports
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("designs", nargs="*", help="folders in designs/, all of them if none is given")
    parser.add_argument("--runs", type=int, default=5, help="how many ordinary keys to ask for")
    args = parser.parse_args()
    names = args.designs or sorted(path.parent.name for path in (HERE / "designs").glob("*/bugs.json"))
    with ThreadPoolExecutor(3) as pool:  # each one builds a simulation, which takes a processor core and memory
        results = list(pool.map(lambda name: compare(HERE / "designs" / name, args.runs), names))
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results/compare.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")
    print(summary(results))


if __name__ == "__main__":
    main()
