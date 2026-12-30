"""Shows the agent at work without an API key, from answers that Nemotron gave before.

    python3 replay.py            all four demonstrations
    python3 replay.py queue      only this one

This is a replay: no model is called. Each line that starts with "recorded:" comes from a live run with Nemotron, and the files of
those runs are in recorded/ and ../march-test. Everything else happens now: AnTT checks the recorded answers again, and Verilator
runs the circuits.
"""
import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

import antt
from agent import load_contract, renamed
from sequences import Tester, table
from simulate import simulate
from token_factory import Reply
from write_model import complaints, write_model

HERE = Path(__file__).resolve().parent
RECORDED, DESIGNS, MARCH = HERE / "recorded", HERE / "designs", HERE.parent / "march-test"
RAM_RUN = 7  # the run in nemotron_full.json that found the RAM test of the README. The first one is 0


class Recorded:
    """Stands in for Nemotron, and gives its recorded answers in their order, whatever it is asked. It can't call a model."""

    def __init__(self, answers: list[str]):
        self.answers, self.spent = list(answers), 0.0

    def ask(self, messages: list[dict], effort: str = "medium") -> Reply:
        if not self.answers:
            raise RuntimeError("The checks now ask for more answers than were recorded, so this replay can't go on.")
        return Reply(self.answers.pop(0), 0.0, True)


def recorded(text: str) -> None:
    print("\n".join(f"recorded: {line}".rstrip() for line in text.strip().splitlines()))


def from_table(folder: Path, name: str, circuits: list[Path]) -> None:
    """The steps of agent.py for a circuit without memory, after the table was read."""
    contract = load_contract(folder / "contract.json", (DESIGNS / name / f"{name}.sv").read_text())
    print("The table that Nemotron copied from the picture. Only this result was recorded, not each of its readings:\n")
    recorded((folder / "contract.md").read_text())
    print("\nIn the recorded run, nobody checked this table. Compare it with the picture yourself, as you would in a live run.\n")

    record = json.loads((folder / "attempts.json").read_text())
    key = contract.expected()
    if (antt.home() / "antt").is_file():
        proof = write_model(Recorded([attempt["answer"] for attempt in record["attempts"]]), contract, len(record["attempts"]))
        for number, (attempt, before) in enumerate(zip(proof.attempts, record["attempts"]), 1):
            print(f"Model {number} of Nemotron:\n")
            recorded(attempt.text or attempt.answer)
            print(f"\nAnTT, now: {'proved' if attempt.proven else 'refused'}"
                  + ("" if attempt.proven == before["proven"] else ", which is NOT what it said in the recorded run"))
            if not attempt.proven:
                print(complaints(attempt.output).strip())
            print()
        if not proof.proven:
            raise SystemExit("There is no proven answer key, so no circuit was tested.")
        if antt.answer_key(contract) != key:
            raise SystemExit("The proven key and the contract disagree. That is a bug in this agent, so don't use the key.")
        print("Verilator, now, with the proven key:")
    else:
        print("The proof checker isn't installed, so Nemotron's model is NOT checked here. ./get_antt.sh gets it.\n"
              "Verilator, now, with an unproven key that comes straight from the table:")
    for path in circuits:
        print(f"{path.name}: {simulate(name, contract.inputs, contract.outputs, renamed(path, name), key)}")


def alu() -> None:
    """The calculator's ALU, whose overflow light has a real bug."""
    print("Picture: designs/lab9ALU/table.png\n")
    from_table(RECORDED / "alu", "lab9ALU", [DESIGNS / "lab9ALU/lab9ALU.sv", DESIGNS / "lab9ALU/fixed.sv"])


def decoder() -> None:
    """A page that differs from the usual part: four rows of a decoder's table have exchanged their outputs."""
    print("Picture: recorded/decoder/changed_table.png\n")
    from_table(RECORDED / "decoder", "dec138", [DESIGNS / "dec138/dec138.sv"])
    print("The circuit is the usual decoder, so it has to fail against this changed page. If Nemotron had written down what it\n"
          "expected instead of what is there, the circuit would have passed.")


def queue() -> None:
    """A queue that drops its bytes after 256 clock edges without a read, which the random test misses."""
    folder = DESIGNS / "fifo8"
    contract = load_contract(folder / "contract.json", (folder / "fifo8.sv").read_text())
    steps = [tuple(step) for step in json.loads((RECORDED / "queue/fifo8_buggy-search.json").read_text())["failure"]["steps"]]
    print(contract.markdown())
    with Tester(contract, renamed(folder / "fifo8_buggy.sv", "fifo8")) as buggy:
        print(f"Verilator, now: fifo8_buggy.sv: {buggy.test()}\n")
        print("In the recorded run, Nemotron then read the circuit and gave inputs that break the contract. Only those inputs were\n"
              "saved, after the agent had made them as short as it could, and not the words of the answer:\n")
        recorded(f"{len(steps)} clock edges: " + "; ".join(spans(steps, [port.name for port in contract.inputs])))
        failure = buggy.fails(steps)
        print("\nVerilator, now, with these inputs: " + ("fifo8_buggy.sv fails" if failure else "fifo8_buggy.sv does NOT fail"))
        if failure:
            print(table(contract, failure))
    with Tester(contract, (folder / "fifo8.sv").read_text()) as correct:
        print(f"\nThe correct queue, fifo8.sv, {'FAILS' if correct.fails(steps) else 'passes'} with the same inputs.")


def spans(steps: list[tuple], names: list[str]) -> list[str]:
    """Says a sequence of inputs in words, with equal steps in one part."""
    parts: list[list] = []
    for number, step in enumerate(steps, 1):
        if parts and parts[-1][2] == step:
            parts[-1][1] = number
        else:
            parts.append([number, number, step])
    return [(f"edge {first}: " if first == last else f"edges {first} to {last}: ")
            + ", ".join(f"{name}={value}" for name, value in zip(names, step)) for first, last, step in parts]


def ram() -> None:
    """Nemotron tries to design a RAM test that catches all 14 kinds of fault, and AnTT judges every try."""
    if not (antt.home() / "antt").is_file():
        print("This one needs the proof checker, because AnTT judges every answer. ./get_antt.sh gets it.")
        return
    sys.path.insert(0, str(MARCH))
    import ask_nemotron
    runs = json.loads((MARCH / "nemotron_full.json").read_text())["runs"]
    run = runs[RAM_RUN]
    ask_nemotron.Nemotron = lambda: Recorded([entry["answer"] for entry in run["tries"]])
    print(f"This is one of the {sum(bool(one['solved']) for one in runs)} runs of {len(runs)} that found such a test. "
          f"AnTT now judges its {len(run['tries'])} answers again.\n", flush=True)
    with contextlib.redirect_stdout(io.StringIO()):  # its own summary has a cost, which is 0 here
        now = ask_nemotron.design("full", 1)
    for number, (entry, before) in enumerate(zip(now["tries"], run["tries"]), 1):
        last = (before["answer"].strip().splitlines() or ["(empty)"])[-1]
        recorded(f"answer {number}: {last}")
        if "problem" in entry:
            found = "This answer has no test that can be judged"
        elif not entry["fair"]:
            found = "AnTT, now: wrong, because a memory without a fault fails it"
        else:
            missed = len(entry["missed"])
            found = f"AnTT, now: {entry['steps']} steps, " + (f"overlooks {missed} of 33 faults" if missed else
                                                             "proven to catch all 33 faults")
        print(found + ("" if entry == before else ", which is NOT what it said in the recorded run"))
    if now["solved"]:
        first = next(number for number, entry in enumerate(now["tries"], 1) if entry.get("test") == now["solved"])
        print(f"\nThe shortest proven test is the one in answer {first}. It goes to each address {now['steps']} times.")
    else:
        print("\nNo test was proven.")


DEMOS = {"alu": alu, "decoder": decoder, "queue": queue, "ram": ram}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("demos", nargs="*", metavar="DEMO", help=f"{', '.join(DEMOS)}, or all of them if none is given")
    chosen = parser.parse_args().demos
    if unknown := set(chosen) - set(DEMOS):
        parser.error(f"there is no demonstration named {', '.join(sorted(unknown))}, only {', '.join(DEMOS)}")
    print('REPLAY. No model is called. Each line that starts with "recorded:" comes from a live run with NVIDIA Nemotron 3.5 Super\n'
          "VL on Nebius Token Factory, on 2026-12-27 for the RAM test and on 2026-12-29 for the others. The proof checker and the\n"
          "simulator run now, on this computer.")
    for name in chosen or DEMOS:
        print(f"\n=== {name}: {DEMOS[name].__doc__}\n", flush=True)
        DEMOS[name]()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as error:
        raise SystemExit(str(error)) from None
