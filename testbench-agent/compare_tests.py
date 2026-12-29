"""Compares three ways to test a circuit, which all start from the same picture and the same model, without a person.

- agent: Nemotron copies the table, and writes a model of it that AnTT proves. Nobody corrects the table.
- key: Nemotron writes a Python program that gives the right outputs, and the circuit is compared with it for every input.
- testbench: Nemotron writes a self-checking testbench in SystemVerilog, and may correct it twice if it doesn't build.

A test is only of use if it passes the correct circuit. It should then fail every version with a bug: the ones in bugs.json, and
the ones that mutants.py makes. Every answer is added to a file at once, so that a run can go on after an interruption.
"""
import argparse
import hashlib
import json
import pickle
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import cache
from pathlib import Path

import antt
from agent import load_contract
from bugs import versions_of
from compare import score
from compare_reading import exchanged
from draw_tables import draw_table
from mutants import mutants
from plain_key import NoKey, run_key, write_key
from plain_testbench import NoTestbench, run_testbench, write_testbench
from read_table import Reading, read_table
from rules import RuleError, read_ports
from simulate import responses
from table import Table
from token_factory import MODEL, Nemotron
from write_model import write_model

HERE = Path(__file__).resolve().parent
RECORD = HERE / "measured/compare_tests.jsonl"
WAYS = ("agent", "key", "testbench")


@cache
def versions(folder: Path) -> tuple[str, dict[str, str], dict[str, str], dict[str, list[str]]]:
    """The correct circuit, its versions with our bugs, and those of the program if every input can be tried.

    Also what each of them gives for every input. The correct circuit has no name there. Building all of this takes a while,
    so it is kept in results/.
    """
    good, planted = versions_of(folder)
    if not (folder / "table.png").exists():
        return good, planted, {}, {}
    text = json.dumps([good, planted, (HERE / "mutants.py").read_text()])
    kept = HERE / f"results/versions-{folder.name}-{hashlib.sha256(text.encode()).hexdigest()[:16]}.pickle"
    if not kept.exists():
        made = mutants(good)
        outputs = responses(*read_ports(good), [good, *planted.values(), *made.values()])
        kept.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=kept.parent, delete=False) as file:
            pickle.dump((good, planted, made, dict(zip(["", *planted, *made], outputs))), file)
        Path(file.name).replace(kept)
    return pickle.loads(kept.read_bytes())


def key_result(key: list[int], folder: Path, right: list[int]) -> dict:
    """How a key does. For a changed table there is no circuit, so it only says whether the key is right."""
    wrong = sum(one != other for one, other in zip(key, right, strict=True))
    if folder.name == "changed":
        return {"right": not wrong, "wrong_entries": wrong}
    buggy = dict(versions(folder)[3])
    result = score(key, buggy.pop(""), buggy)
    return {"right": not wrong, "wrong_entries": wrong, "false_alarm": result.false_alarm, "missed": result.missed}


def after_corrections(reading: Reading, right: Table) -> bool:
    """Whether the contract is right once a person has corrected every cell and row that the agent marked."""
    table = reading.table
    if [place for place in table.places] != [place for place in right.places] or len(table.rows) != len(right.rows):
        return False
    marked = {(doubt.row, doubt.column) for doubt in reading.doubts}
    fixed = table.changed({(r, c): right.rows[r][c] for r in range(len(right.rows)) for c in range(len(right.columns))
                           if (r, c) in marked or r in reading.unread})
    return not fixed.problem() and fixed.contract().expected() == right.contract().expected()


def one(job: tuple[str, str, int | None, int]) -> dict:
    """One attempt of one way. The seed says which rows of the table exchange their outputs, and None means none."""
    way, name, seed, run = job
    folder, model = HERE / "designs" / name, Nemotron()
    circuit = folder / f"{name}.sv"
    record = {"way": way, "circuit": name, "seed": seed, "run": run, "model": MODEL}
    source = circuit.read_text()
    with tempfile.TemporaryDirectory() as scratch:
        antt.BUILD, image, home = Path(scratch), folder / "table.png", folder
        try:
            if way == "testbench":
                if image.exists():
                    bench, fixes = write_testbench(model, source, image)
                else:
                    bench, fixes = write_testbench(model, source, None, load_contract(folder / "contract.json", source).markdown())
                good, planted, made, _ = versions(folder)
                verdicts, tried = run_testbench(bench, [good, *planted.values(), *made.values()], clocked=not image.exists())
                names = [*planted, *made]
                record |= {"answer": bench, "fixes": fixes, "correct_circuit": verdicts[0], "tried": tried,
                           "missed": [bug for bug, verdict in zip(names, verdicts[1:]) if verdict == "passed"],
                           "silent": [bug for bug, verdict in zip(names, verdicts[1:]) if verdict == "nothing"]}
            else:
                if seed is not None:
                    drawing, data = exchanged(name, seed)
                    image, home = Path(scratch) / "table.png", Path("changed")
                    draw_table(image, *drawing)
                    table = Table.from_json(*read_ports(source), data)
                    right = table.contract().expected()
                else:
                    table = Table.from_json(*read_ports(source), json.loads((folder / "contract.json").read_text()))
                    right = load_contract(folder / "contract.json", source).expected()
                if way == "key":
                    key, record["answer"] = write_key(model, circuit, image)
                    record |= key_result(key, home, right)
                else:
                    reading = read_table(model, circuit, image)
                    record |= {"answer": reading.table.to_json(), "reading_cost": model.spent, "marked": len(reading.doubts),
                               "marked_rows": len(reading.unread), "right_after_corrections": after_corrections(reading, table)}
                    contract = reading.table.contract()
                    record |= {"contract_right": contract.expected() == right}
                    proof = write_model(model, contract)
                    record |= {"attempts": len(proof.attempts), "proven": proof.proven, "model_text": proof.attempts[-1].text}
                    if not proof.proven:
                        raise NoKey("no model was proven")
                    record |= key_result(antt.answer_key(contract), home, right)
        except (NoKey, NoTestbench, RuleError, RuntimeError) as error:
            record["error"] = str(error)[:500]
    return record | {"cost": round(model.spent, 6)}


def summary(records: list[dict]) -> str:
    """One line for each circuit: how many tests pass the correct circuit, and what those that do so find.

    A testbench that stops without a verdict on a version with a bug has found it, since it doesn't say that it passed.
    """
    def cell(name: str, way: str) -> str:
        runs = [r for r in records if r["circuit"] == name and r["way"] == way and r["seed"] is None]
        if not runs:
            return "-"
        good, planted, made, _ = versions(HERE / "designs" / name)
        usable = [r for r in runs if passes(r)]
        found = [len(planted) + len(made) - len(r["missed"]) for r in usable]
        all_found = f"{sum(found)} of {len(usable) * (len(planted) + len(made))} bugs" if usable else "-"
        return f"{len(usable)} of {len(runs)}, {all_found}"

    names = list(dict.fromkeys(record["circuit"] for record in records))
    lines = ["| Circuit | " + " | ".join(WAYS) + " |", "|---" * (len(WAYS) + 1) + "|"]
    lines += [f"| {name} | " + " | ".join(cell(name, way) for way in WAYS) + " |" for name in sorted(names)]
    for way in ("agent", "key"):
        changed = [r for r in records if r["seed"] is not None and r["way"] == way]
        lines.append(f"\nChanged tables, {way}: {sum(r.get('right', False) for r in changed)} of {len(changed)} keys are right")
    votes = votes_of(records)
    for title, some in (("five ordinary keys", {group: right for group, right in votes.items() if group[1] is None}),
                        ("ordinary keys for a changed table", {group: right for group, right in votes.items() if group[1] is not None})):
        if some:
            lines.append(f"\nVote of {title}: right in {sum(some.values())} of {len(some)} cases. Wrong: "
                         + (", ".join(sorted({group[0] for group, right in some.items() if not right})) or "none"))
    lines.append("\nCost: " + ", ".join(f"{way} ${sum(costs) / len(costs):.4f} each" for way in WAYS
                                      if (costs := [r["cost"] for r in records if r["way"] == way]))
                 + f", ${sum(r['cost'] for r in records):.2f} in all")
    return "\n".join(lines)


def votes_of(records: list[dict], five: int = 5) -> dict[tuple, bool]:
    """Whether the most common entries of a few ordinary keys are right, for all that were asked for with the same picture.

    On the picture as it is, five keys vote. On a changed one, as many as there are, if there is more than one.
    """
    groups: dict = {}
    for r in records:
        if r["way"] == "key":
            groups.setdefault((r["circuit"], r["seed"], r["run"] // five), []).append(r)
    votes = {}
    for group, members in sorted(groups.items(), key=str):
        if len(members) < (five if group[1] is None else 2):
            continue
        name, inputs, outputs = ports = read_ports((HERE / "designs" / group[0] / f"{group[0]}.sv").read_text())
        data = json.loads((HERE / "designs" / name / "contract.json").read_text()) if group[1] is None else exchanged(name, group[1])[1]
        keys = [run_key(r["answer"], inputs, outputs) for r in members if "error" not in r]
        most = [Counter(entries).most_common(1)[0][0] for entries in zip(*keys)]
        votes[group] = most == Table.from_json(*ports, data).contract().expected()
    return votes


def passes(record: dict) -> bool:
    """Whether the test accepts the correct circuit."""
    return "error" not in record and (record["correct_circuit"] == "passed" if record["way"] == "testbench" else record["right"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", nargs="*", help="folders in designs/, all of those with bugs if none is given")
    parser.add_argument("--ways", nargs="*", choices=WAYS, default=WAYS)
    parser.add_argument("--runs", type=int, default=5, help="how many tests of each circuit to ask for, in each way")
    parser.add_argument("--changed", type=int, default=0, help="how many changed versions of each table to try, without a testbench")
    parser.add_argument("--repeats", type=int, default=1, help="how many tests of each changed version to ask for")
    parser.add_argument("--most", type=float, default=1.0, help="stop asking after this many dollars")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--summary", action="store_true", help="only show what was measured before")
    args = parser.parse_args()
    RECORD.parent.mkdir(exist_ok=True)
    records = [json.loads(line) for line in RECORD.read_text().splitlines()] if RECORD.exists() else []
    if not args.summary:
        names = args.designs or sorted(path.parent.name for path in (HERE / "designs").glob("*/bugs.json"))
        jobs = []
        for name in names:
            drawn = (HERE / "designs" / name / "table.png").exists()
            for way in args.ways if drawn else [way for way in args.ways if way == "testbench"]:
                jobs += [(way, name, None, run) for run in range(args.runs)]
                rows = len(json.loads((HERE / "designs" / name / "contract.json").read_text()).get("rows", ()))
                if way != "testbench" and rows >= 4:  # two pairs of rows exchange their outputs
                    jobs += [(way, name, seed, run) for seed in range(args.changed) for run in range(args.repeats)]
        done = {(r["way"], r["circuit"], r["seed"], r["run"]) for r in records}
        jobs, spent = [job for job in jobs if job not in done], 0.0
        with ProcessPoolExecutor(args.workers) as pool, RECORD.open("a") as file:
            list(pool.map(versions, [HERE / "designs" / name for name in names]))
            asked = {pool.submit(one, job): job for job in jobs}
            for future in as_completed(asked):
                if future.cancelled():
                    continue
                try:
                    record = future.result()
                except Exception as error:  # such as a server that doesn't answer. It is asked again next time
                    print(asked[future], repr(error)[:300])
                    continue
                records.append(record)
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
                file.flush()
                spent += record["cost"]
                if spent > args.most:
                    for waiting in asked:
                        waiting.cancel()
    print(summary(records))


if __name__ == "__main__":
    main()
