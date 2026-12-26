"""Tests a SystemVerilog circuit against an answer key that is proven to follow its function table.

1. Nemotron copies the function table from a picture. It does so several times, and the copies are compared.
2. You check the table. It is the contract, and nothing after this step can change it.
3. Nemotron writes a model of the circuit in AnTT, the proof language of Rattle. AnTT accepts it only with a proof that
   it meets the contract for every input.
4. AnTT works out the answer key from the proven model, and Verilator compares the circuit with it for every input.
"""
import argparse
import json
import re
from pathlib import Path

import antt
from read_table import Reading, read_table
from rules import Contract, RuleError, read_ports
from simulate import simulate, testbench
from table import Table
from token_factory import MODEL, Nemotron
from write_model import check, complaints, write_model

HERE = Path(__file__).resolve().parent


def load_contract(path: Path, source: str) -> Contract:
    """Reads a contract that a person has approved: a copied table, or a list of rules."""
    name, inputs, outputs = read_ports(source)
    data = json.loads(path.read_text())
    contract = (Contract(name, inputs, outputs, data["rules"]) if "rules" in data
                else Table.from_json(name, inputs, outputs, data).contract())
    problem = contract.problem()
    if problem:
        raise RuleError(problem)
    return contract


def describe(reading: Reading, asked: int) -> str:
    """What a person needs to check a table against its picture."""
    lines = [reading.table.markdown(reading.doubts), "",
             f"{reading.copies} of {asked} copies had the same columns and rows, and each cell shows their most common text."]
    for doubt in reading.doubts:
        votes = ", ".join(f"{text!r} (`{meaning}`) {count} times" for text, meaning, count in doubt.votes)
        lines.append(f"Not sure about row {doubt.row + 1}, {reading.table.columns[doubt.column].heading}: read as {votes}.")
    return "\n".join(lines)


def approve(reading: Reading, asked: int, out: Path, yes: bool) -> Contract | None:
    """Saves the table, shows it, and waits for a yes. Without one, the saved file can be corrected by hand."""
    (out / "contract.json").write_text(json.dumps(reading.table.to_json(), indent=1, ensure_ascii=False) + "\n")
    text = describe(reading, asked)
    (out / "contract.md").write_text(text + "\n")
    print(text)
    if not yes and input("\nIs this the table in the picture? [yes/no] ").strip().lower() not in ("y", "yes"):
        print(f"Correct {out / 'contract.json'}, and run this again with --contract {out / 'contract.json'}")
        return None
    return reading.table.contract()


def proven_key(contract: Contract, saved: Path | None, attempts: int, out: Path) -> list[int] | None:
    """Gets a proven model, from a file or from Nemotron, and has the proof checker work it out for every input."""
    if saved:
        verdict = check(contract, saved.read_text())
        print(f"{saved.name}: {'proved' if verdict.proven else 'refused'}")
        if not verdict.proven:
            print(complaints(verdict.output))
            return None
        return antt.answer_key(contract)
    proof = write_model(Nemotron(), contract, attempts)
    for number, attempt in enumerate(proof.attempts, 1):
        print(f"model {number}: {'proved' if attempt.proven else 'refused'}")
    (out / "attempts.json").write_text(json.dumps(proof.to_json(), indent=1, ensure_ascii=False) + "\n")
    if not proof.proven:
        return None
    print(f"{MODEL} wrote a model that meets the contract for ${proof.cost:.3f}")
    (out / "model.antt").write_text(proof.attempts[-1].text + "\n")
    return antt.answer_key(contract)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("circuit", type=Path, help="the .sv file of the circuit, with one port on each line")
    parser.add_argument("others", type=Path, nargs="*", help="more versions of the circuit to test with the same key")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--table", type=Path, help="a picture of the function table")
    source.add_argument("--contract", type=Path, help="a contract that you approved before, as a .json file")
    parser.add_argument("--yes", action="store_true", help="approve the copied table without asking")
    parser.add_argument("--copies", type=int, default=5, help="how many times to copy the table")
    parser.add_argument("--attempts", type=int, default=5, help="how many models to try")
    parser.add_argument("--model", type=Path, help="check this saved model, an .antt file, instead of asking for one")
    parser.add_argument("--unproven", action="store_true", help="skip the proof, and work the key out from the contract")
    args = parser.parse_args()

    text = args.circuit.read_text()
    name, inputs, outputs = read_ports(text)
    out = HERE / "out" / name
    out.mkdir(parents=True, exist_ok=True)
    try:
        if args.contract:
            contract = load_contract(args.contract, text)
        else:
            model = Nemotron()
            reading = read_table(model, args.circuit, args.table, args.copies)
            print(f"{MODEL} read {args.table.name} for ${model.spent:.3f}\n")
            contract = approve(reading, args.copies, out, args.yes)
    except RuleError as error:
        raise SystemExit(f"There is no usable contract: {error}")
    if contract is None:
        return

    key = contract.expected() if args.unproven else proven_key(contract, args.model, args.attempts, out)
    if key is None:
        raise SystemExit("There is no proven answer key, so no circuit was tested.")
    if key != contract.expected():
        raise SystemExit("The proven key and the contract disagree. That is a bug in this agent, so don't use the key.")
    (out / "key.hex").write_text("".join(f"{entry:x}\n" for entry in key))
    (out / "testbench.sv").write_text(testbench(name, inputs, outputs))
    print(f"The {'unproven' if args.unproven else 'proven'} key and a testbench are in {out}")
    for circuit in [args.circuit, *args.others]:
        source_text = re.sub(r"\bmodule\s+\w+", f"module {name}", circuit.read_text(), count=1)
        print(f"{circuit.name}: {simulate(name, inputs, outputs, source_text, key)}")


if __name__ == "__main__":
    main()
