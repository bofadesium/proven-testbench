"""Tests a SystemVerilog circuit against a contract that you approve, and proves what a test can't show.

A circuit without memory, from the function table in its datasheet:
1. Nemotron copies the table from a picture. It does so several times, as a whole and row by row, and the agent marks the
   cells where the readings differ.
2. You check the table. It is the contract, and nothing after this step can change it.
3. Nemotron writes a model of the circuit in AnTT, the proof language of Rattle. AnTT accepts it only with a proof that
   it meets the contract for every input.
4. AnTT works out the answer key from the proven model, and Verilator compares the circuit with it for every input.

A circuit with memory, from a contract that counts what happened since the reset:
1. Verilator runs the circuit on random sequences of inputs. If one breaks the contract, you get the shortest one.
2. If they all pass, Nemotron reads the circuit. It has to give either facts from which AnTT proves the circuit right for
   every sequence of inputs, or a sequence on which Verilator shows that it is wrong.
"""
import argparse
import json
import re
from pathlib import Path

from openai import OpenAIError

import antt
import sequences
from clocked import ClockedContract
from invariant import Induction, facts_in, find_facts
from netlist import Circuit, NetlistError, memory_in
from read_table import Reading, read_table
from rules import Contract, RuleError, check_size, read_ports, uncommented
from simulate import set_at_once, simulate, testbench
from table import Table
from token_factory import MODEL, Nemotron
from write_model import check, complaints, write_model

HERE = Path(__file__).resolve().parent


def load_contract(path: Path, source: str) -> Contract | ClockedContract:
    """Reads a contract that a person has approved: a copied table, a list of rules, or rules about a circuit with memory."""
    name, inputs, outputs = read_ports(source)
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as error:
        raise RuleError(f"{path} is not JSON: {error}") from error
    if not isinstance(data, dict) or not data.keys() & {"rules", "columns"}:
        raise RuleError(f'{path} has neither "rules" nor the "columns" of a table')
    if "clock" in data:
        return ClockedContract(source, data)
    contract = (Contract(name, inputs, outputs, data["rules"]) if "rules" in data
                else Table.from_json(name, inputs, outputs, data).contract())
    problem = contract.problem()
    if problem:
        raise RuleError(problem)
    return contract


def describe(reading: Reading, asked: int) -> str:
    """What a person needs to check a table against its picture."""
    table, compared = reading.table, len(reading.table.rows) - len(reading.unread)
    lines = [table.markdown(reading.doubts, reading.unread), "",
             f"{reading.copies} of {asked} copies had the same columns and rows, and each cell shows their most common text.",
             f"{compared} of {len(table.rows)} rows were also read by themselves, which counts more than the copies."]
    for doubt in reading.doubts:
        votes = ", ".join(f"{text!r} (`{meaning}`) {f'{count} times' if count > 1 else 'once'}"
                          for text, meaning, count in doubt.votes)
        line = f"Not sure about row {doubt.row + 1}, {table.columns[doubt.column].heading}: the copies have {votes}."
        if doubt.alone and any(text != doubt.alone for text, _, _ in doubt.votes):
            line += f" By itself, it was read as {doubt.alone!r}."
        if doubt.asked:
            line += " Asked only for the meaning, Nemotron said " + ", ".join(
                f"`{meaning}` {f'{count} times' if count > 1 else 'once'}" for meaning, count in doubt.asked) + "."
        if doubt.fits:
            line += f" Worked examples fit `{doubt.fits}`."
        lines.append(line)
    for row, text in reading.unread.items():
        lines.append(f"Not sure about row {row + 1}: by itself, it was read as {text!r}." if text else
                     f"Not sure about row {row + 1}: it couldn't be read by itself.")
    return "\n".join(lines)


def approve(reading: Reading, asked: int, out: Path, yes: bool) -> Contract | None:
    """Saves the table, shows it, and waits for a yes. Without one, the saved file can be corrected by hand."""
    (out / "contract.json").write_text(json.dumps(reading.table.to_json(), indent=1, ensure_ascii=False) + "\n")
    text = describe(reading, asked)
    (out / "contract.md").write_text(text + "\n")
    print(text)
    try:
        approved = yes or input("\nIs this the table in the picture? [yes/no] ").strip().lower() in ("y", "yes")
    except EOFError:  # there is nobody to ask, as in a script
        approved = False
        print()
    if not approved:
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


def renamed(path: Path, name: str) -> str:
    """The circuit in a file. Every version of it gets the name that the testbench uses."""
    source = path.read_text()
    code = uncommented(source)
    own = re.search(r"\bmodule\s+(\w+)", code)
    if not own or re.search(rf"\bmodule\s+{name}\b", code):
        return source
    label = re.search(rf"\bendmodule\s*:\s*({own[1]})\b", code)
    for found in filter(None, (label, own)):  # from the back, so that the places stay right
        source = source[:found.start(1)] + name + source[found.end(1):]
    return source


def test_and_prove(contract: ClockedContract, path: Path, facts: Path | None, attempts: int, out: Path) -> None:
    """Tests a circuit with memory on random sequences. If they pass, it looks for a proof about all sequences."""
    source = renamed(path, contract.name)
    try:
        circuit, problem = Circuit(source, contract.name, contract.clock), None
    except NetlistError as error:
        circuit, problem = None, error
    print()
    tested, inside = source, circuit.inside() if circuit else {}
    at_once = {name: lines for name, lines in set_at_once(source).items() if not circuit or circuit.keeps(name)}
    if at_once:
        places = " and ".join(f"{name} (line{'s' * (len(lines) > 1)} {', '.join(map(str, lines))})"
                              for name, lines in at_once.items())
        print(f"Warning: {path.name} sets {places} with = in a clocked block. If another clocked block reads "
              f"{'it' if len(at_once) == 1 else 'them'}, a simulation can differ from the hardware, so use <= there.")
        if circuit:  # the netlist behaves like the hardware in every simulator
            tested, inside = circuit.verilog, circuit.inside(netlist=True)
            print("The results below are for the circuit as Yosys builds it.")
    with sequences.Tester(contract, tested, inside) as tester:
        result = tester.test()
        failure = result.failure
        print(f"{path.name}: {result}" + (". This is the shortest one that was found:" if failure else ""))
        if not failure and attempts:
            try:
                if problem:
                    raise problem
                failure = prove(Induction(contract, circuit), path, source, tester, facts, attempts, out)
            except NetlistError as error:
                print(f"{path.name}: no proof is possible, because {error}")
        if failure:
            print(sequences.table(contract, failure))
            (out / f"{path.stem}-failure.txt").write_text("\n".join(tester.lines(failure.steps)) + "\n")


def prove(induction: Induction, path: Path, source: str, tester: sequences.Tester, facts: Path | None, attempts: int,
          out: Path) -> sequences.Failure | None:
    """Has AnTT prove a circuit right, or returns the inputs by which Nemotron showed that it is wrong."""
    reason = induction.compare(tester.example)
    print("AnTT's copy of the circuit " + (f"can't be compared with the simulation, because {reason}" if reason else
                                          "does the same as the simulation"))
    if facts:
        findings, origin = induction.settle(facts_in(facts.read_text())), f"in {facts.name}"
    else:
        search = find_facts(Nemotron(), induction, source, tester, attempts)
        (out / f"{path.stem}-search.json").write_text(json.dumps(search.to_json(), indent=1, ensure_ascii=False) + "\n")
        for number, findings in enumerate(search.findings, 1):
            print(f"answer {number}: {findings}")
        if search.failure:
            print(f"{MODEL} found inputs that break the contract, for ${search.cost:.3f}. The simulation confirms it:")
            return search.failure
        findings, origin = search.findings[-1], f"that {MODEL} found for ${search.cost:.3f}"
    if findings.proven:
        (out / f"{path.stem}-facts.antt").write_text("\n".join(findings.kept) + "\n")
        print(f"{path.name}: proven right for every sequence of inputs, from the {len(findings.kept)} facts {origin}")
    else:
        print(f"{path.name}: no proof was found, which doesn't have to mean that the circuit is wrong\n{findings.objection}")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("circuit", type=Path, help="the .sv file of the circuit")
    parser.add_argument("others", type=Path, nargs="*", help="more versions of the circuit to test with the same contract")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--table", type=Path, help="a picture of the function table")
    source.add_argument("--contract", type=Path, help="a contract that you approved before, as a .json file")
    parser.add_argument("--yes", action="store_true", help="approve the copied table without asking")
    parser.add_argument("--copies", type=int, default=5, help="how many times to copy the table")
    parser.add_argument("--attempts", type=int, default=5, help="how many times Nemotron may try to get a proof")
    parser.add_argument("--model", type=Path, help="check this saved model, an .antt file, instead of asking for one")
    parser.add_argument("--facts", type=Path, help="the same for a circuit with memory: use the saved facts in this .antt file")
    parser.add_argument("--unproven", action="store_true", help="test only, without a proof")
    args = parser.parse_args()

    text = args.circuit.read_text()
    name, inputs, outputs = read_ports(text)
    out = HERE / "out" / name
    out.mkdir(parents=True, exist_ok=True)
    for circuit in args.others:
        circuit.open().close()  # a wrong path has to show before the work starts
    try:
        if args.contract:
            contract = load_contract(args.contract, text)
        else:
            check_size(name, inputs)
            args.table.open().close()
            model = Nemotron()
            reading = read_table(model, args.circuit, args.table, args.copies)
            print(f"{MODEL} read {args.table.name} for ${model.spent:.3f}\n")
            contract = approve(reading, args.copies, out, args.yes)
    except RuleError as error:
        raise SystemExit(f"There is no usable contract: {error}")
    if contract is None:
        return
    if isinstance(contract, ClockedContract):
        (out / "contract.md").write_text(contract.markdown())
        (out / "testbench.sv").write_text(sequences.testbench(contract))
        print(contract.markdown(), end="")
        for circuit in [args.circuit, *args.others]:
            test_and_prove(contract, circuit, args.facts, 0 if args.unproven else args.attempts, out)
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
        source = renamed(circuit, name)
        result, memory = simulate(name, inputs, outputs, source, key), memory_in(source, name)
        print(f"{circuit.name}: {result}")
        if memory and not result.unsteady:  # otherwise the result says so already
            print(f"Warning: {circuit.name} has {memory}, and the contract is for a circuit without memory. "
                  "In another order of inputs, its outputs may differ.")


if __name__ == "__main__":
    try:
        main()
    except (RuleError, RuntimeError, OSError) as error:  # a file or the circuit can't be read or built, and the message says why
        raise SystemExit(str(error)) from None
    except OpenAIError as error:  # such as a wrong key, or no credits left
        raise SystemExit(f"Token Factory gave no answer: {error}") from None
