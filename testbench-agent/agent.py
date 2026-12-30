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

It ends with status 0 only if every circuit passed, and if everything that you asked for was proven.
"""
import argparse
import contextlib
import json
import re
import sys
from pathlib import Path

from openai import OpenAIError

import antt
import sequences
from clocked import ClockedContract
from invariant import Induction, facts_in, find_facts
from netlist import Circuit, NetlistError, as_built, left_out
from read_table import Reading, read_table
from rules import Contract, RuleError, check_keys, check_size, read_ports, uncommented
from simulate import set_at_once, simulate, testbench
from table import Table
from token_factory import MODEL, Nemotron
from write_model import check, complaints, write_model

HERE = Path(__file__).resolve().parent


def load_contract(path: Path, source: str) -> Contract | ClockedContract:
    """Reads a contract that a person has approved: a copied table, a list of rules, or rules about a circuit with memory."""
    name, inputs, outputs = read_ports(source)

    def once(pairs):  # of two equal keys, JSON would silently take the last one
        keys = [key for key, _ in pairs]
        twice = {key for key in keys if keys.count(key) > 1}
        if twice:
            raise RuleError(f"{path} has {' and '.join(map(repr, sorted(twice)))} twice in one place")
        return dict(pairs)

    try:
        data = json.loads(path.read_text(), object_pairs_hook=once)
    except json.JSONDecodeError as error:
        raise RuleError(f"{path} is not JSON: {error}") from error
    if not isinstance(data, dict) or not data.keys() & {"rules", "columns"}:
        raise RuleError(f'{path} has neither "rules" nor the "columns" of a table')
    approved = data.get("ports", {})
    for port in [*inputs, *outputs]:
        if approved and approved.get(port.name) != port.bits:
            raise RuleError(f"{path} was approved for a circuit " + (
                f"in which {port.name} has {counted(approved[port.name], 'bit')}, and here it has {port.bits}"
                if port.name in approved else f"without a port {port.name}"))
    gone = approved.keys() - {port.name for port in [*inputs, *outputs]}
    if gone:
        raise RuleError(f"{path} was approved for a circuit that also has {' and '.join(sorted(gone))}")
    if "clock" in data:
        return ClockedContract(source, data)
    check_keys(data, "rules ports" if "rules" in data else "columns rows meanings ports", "the contract")
    if "rules" in data:
        contract = Contract(name, inputs, outputs, data["rules"])
    else:
        table = Table.from_json(name, inputs, outputs, data)
        for column in data["columns"]:
            check_keys(column, "heading signal when", f"column {column['heading']!r}")
        if table.notes:  # Nemotron's answers may differ from the table that a person then approves, but not that table
            raise RuleError(f"{path} doesn't say clearly what it means. {' '.join(table.notes)}")
        contract = table.contract()
    problem = contract.problem()
    if problem:
        raise RuleError(problem)
    return contract


def counted(number: int, what: str) -> str:
    return f"{number:,} {what}{'s' * (number != 1)}"


def other_ports(source: str, wanted: tuple) -> str:
    """How a version of a circuit differs from the ports that the contract is about, or nothing.

    A simulator would cut off the bits that don't fit, or leave an input open, and might still show the right outputs.
    """
    try:
        found = read_ports(source)
    except RuleError as error:
        return str(error)
    for kind, some, others in zip(("input", "output"), wanted[1:], found[1:]):
        bits, own = ({port.name: port.bits for port in ports} for ports in (some, others))
        for name in dict.fromkeys([*bits, *own]):
            if name not in own:
                return f"it has no {kind} {name}"
            if name not in bits:
                return f"the contract doesn't know its {kind} {name}"
            if bits[name] != own[name]:
                return f"its {kind} {name} has {counted(own[name], 'bit')} instead of {bits[name]}"
    return ""


def gaps(contract: Contract | ClockedContract) -> list[str]:
    """Names the inputs that a contract leaves out, because a table may have lost a column, and rules without any input."""
    notes, unused, idle = [], contract.unused(), contract.idle() if isinstance(contract, Contract) else []
    if unused:
        notes.append(f"Note: the contract doesn't mention the input{'s' * (len(unused) > 1)} {', '.join(unused)}. "
                     "So the outputs have to be the same whatever is there.")
    for number in idle:
        notes.append(f"Note: no input meets the condition of {'row' if contract.rows else 'rule'} {number}, so it says nothing.")
    return notes


def describe(reading: Reading, asked: int) -> str:
    """What a person needs to check a table against its picture."""
    table, compared = reading.table, len(reading.table.rows) - len(reading.unread)
    lines = [table.markdown(reading.doubts, reading.unread), "",
             f"{reading.copies} of {asked} copies had the same columns and rows, and each cell shows their most common text.",
             f"{compared} of {len(table.rows)} rows were also read by themselves, which counts more than the copies.",
             *reading.missing, *table.notes, *gaps(table.contract())]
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
    table = reading.table
    ports = {"ports": {port.name: port.bits for port in [*table.inputs, *table.outputs]}}
    (out / "contract.json").write_text(json.dumps(ports | table.to_json(), indent=1, ensure_ascii=False) + "\n")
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


def other_code(path: Path, source: str) -> list[str]:
    macros = left_out(source)
    return [f"{path.name} has other code for when {' or '.join(macros)} is defined, and that wasn't tested."] if macros else []


def test_and_prove(contract: ClockedContract, path: Path, facts: Path | None, attempts: int, out: Path) -> bool:
    """Tests a circuit with memory on random sequences. If they pass, it looks for a proof about all sequences.

    Returns whether the circuit passed, and was proven right if there were attempts.
    """
    source = renamed(path, contract.name)
    built = as_built(source, contract.name)
    if built.conflict:
        print(f"\n{path.name}: fails, because {built.conflict}")
        return False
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
        failure, passed, where = result.failure, not result.failing, ""
        if passed and not at_once:  # the source may have parts that only a simulator sees
            again = None
            with contextlib.suppress(RuntimeError):
                if built.verilog:
                    with sequences.Tester(contract, built.verilog) as other:
                        again = other.test()
            if again and again.failing:
                result, failure, passed, where = again, again.failure, False, "as Yosys builds it for hardware, "
            elif built.problem or not again:
                built.problem = built.problem or "Verilator can't run the netlist that Yosys builds"
                print(f"Warning: {built.problem}. So only its source was tested, and not what hardware would do.")
        print(f"{path.name}: {where}{result}" + (". This is the shortest one that was found:" if failure else ""))
        for note in [*result.notes, *other_code(path, source)] if passed else ():
            print(f"Warning: {note}")
        if passed and attempts:
            passed = False
            try:
                if problem:
                    raise problem
                passed, failure = prove(Induction(contract, circuit), path, source, tester, facts, attempts, out)
            except NetlistError as error:
                print(f"{path.name}: no proof is possible, because {error}")
        if passed and attempts and result.notes:
            print("The proof is about what the contract says, so what the warning names is still unchecked.")
        if failure:
            print(sequences.table(contract, failure))
            (out / f"{path.stem}-failure.txt").write_text("\n".join(tester.lines(failure.steps)) + "\n")
    return passed


def prove(induction: Induction, path: Path, source: str, tester: sequences.Tester, facts: Path | None, attempts: int,
          out: Path) -> tuple[bool, sequences.Failure | None]:
    """Has AnTT prove a circuit right. Returns whether it did, and any inputs by which Nemotron showed that it is wrong."""
    reason = induction.compare(tester.example) or induction.compare(tester.wide_example)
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
            return False, search.failure
        findings, origin = search.findings[-1], f"that {MODEL} found for ${search.cost:.3f}"
    if findings.proven:
        (out / f"{path.stem}-facts.antt").write_text("\n".join(findings.kept) + "\n")
        print(f"{path.name}: proven right for every sequence of inputs, from the {counted(len(findings.kept), 'fact')} {origin}"
              + (". That is about AnTT's copy, which couldn't be compared with the circuit" if reason else ""))
    else:
        print(f"{path.name}: no proof was found, which doesn't have to mean that the circuit is wrong\n{findings.objection}")
    return findings.proven, None


def test_all_inputs(contract: Contract, path: Path, key: list[int]) -> bool:
    """Compares a circuit without memory with the key on every input, and returns whether it passed."""
    source = renamed(path, contract.name)
    built = as_built(source, contract.name)
    if built.conflict:
        print(f"{path.name}: fails, because {built.conflict}")
        return False
    try:
        result = simulate(contract.name, contract.inputs, contract.outputs, source, key, built.verilog)
    except RuntimeError:  # the source may have a problem, or only its netlist
        result = simulate(contract.name, contract.inputs, contract.outputs, source, key)
        built.problem = built.problem or "Verilator can't run the netlist that Yosys builds"
    print(f"{path.name}: {result}")
    if built.memory and not result.unsteady:  # otherwise the result says so already
        print(f"Warning: {path.name} has {built.memory}, and the contract is for a circuit without memory. "
              "In another order of inputs, its outputs may differ.")
    if built.problem and not built.memory and not result.failures:
        print(f"Warning: {built.problem}. So only its source was tested, and not what hardware would do.")
    if built.divides and not result.failures:
        print(f"Warning: {path.name} divides by a value that isn't constant. A division by 0 gives 0 here, and may give "
              "something else in hardware.")
    for note in other_code(path, source) if not result.failures else ():
        print(f"Warning: {note}")
    return not result.failures


def main() -> bool:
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
        return False
    versions, passed = [args.circuit], True
    for circuit in args.others:
        difference = other_ports(renamed(circuit, name), (name, inputs, outputs))
        if difference:
            passed = False
            print(f"{circuit.name}: not tested, because {difference}")
        else:
            versions.append(circuit)
    if isinstance(contract, ClockedContract):
        (out / "contract.md").write_text(contract.markdown())
        (out / "testbench.sv").write_text(sequences.testbench(contract))
        print(contract.markdown(), end="")
        print("".join(f"{note}\n" for note in gaps(contract)), end="")
        for circuit in versions:
            passed &= test_and_prove(contract, circuit, args.facts, 0 if args.unproven else args.attempts, out)
        return passed

    if args.contract:  # a table that was just copied had them before the question
        print("".join(f"{note}\n" for note in gaps(contract)), end="")
    key = contract.expected() if args.unproven else proven_key(contract, args.model, args.attempts, out)
    if key is None:
        raise SystemExit("There is no proven answer key, so no circuit was tested.")
    if key != contract.expected():
        raise SystemExit("The proven key and the contract disagree. That is a bug in this agent, so don't use the key.")
    (out / "key.hex").write_text("".join(f"{entry:x}\n" for entry in key))
    (out / "testbench.sv").write_text(testbench(name, inputs, outputs))
    print(f"The {'unproven' if args.unproven else 'proven'} key and a testbench are in {out}")
    for circuit in versions:
        passed &= test_all_inputs(contract, circuit, key)
    return passed


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except (RuleError, RuntimeError, OSError) as error:  # a file or the circuit can't be read or built, and the message says why
        raise SystemExit(str(error)) from None
    except OpenAIError as error:  # such as a wrong key, or no credits left
        raise SystemExit(f"Token Factory gave no answer: {error}") from None
