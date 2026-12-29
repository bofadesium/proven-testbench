"""Measures how well the agent copies tables, also ones that differ from what Nemotron may expect of a part.

For that it draws each sample table once more, with the outputs of some rows exchanged. It counts the right cells twice: in
the vote of the copies, and after the rows and the formulas were also read by themselves.
"""
import argparse
import json
import random
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from itertools import combinations
from pathlib import Path

from draw_tables import TABLES, draw_table
from read_table import read_table
from row_check import plain
from rules import RuleError, read_ports
from table import Cell, Table
from token_factory import MODEL, Nemotron

HERE = Path(__file__).resolve().parent
PAIRS = 2  # how many pairs of rows exchange their outputs


def approved(name: str) -> tuple[tuple, dict]:
    """A circuit's name and ports, and its approved contract."""
    folder = HERE / "designs" / name
    return read_ports((folder / f"{name}.sv").read_text()), json.loads((folder / "contract.json").read_text())


def exchanged(name: str, seed: int) -> tuple[tuple, dict]:
    """A sample table after some rows have exchanged their outputs: what to draw, and what the copy has to be."""
    ports, contract = approved(name)
    title, groups, drawn, notes = TABLES[name]()
    outputs = {port.name for port in ports[2]}
    first = next(n for n, column in enumerate(contract["columns"]) if (column["signal"] or "").split("[")[0] in outputs)
    last_input = contract["columns"][first - 1]["heading"]
    headings = [heading.strip("[]") for _, columns in groups for heading in columns]
    start = headings.index(last_input) + 1  # a column of names behind the inputs moves with the outputs
    rows, choose = contract["rows"], random.Random(seed)
    pairs = [(one, other) for one, other in combinations(range(len(rows)), 2) if rows[one][first:] != rows[other][first:]]
    while True:
        chosen = choose.sample(pairs, PAIRS)
        if len({row for pair in chosen for row in pair}) < 2 * PAIRS:
            continue
        source = list(range(len(rows)))  # the row that the outputs come from
        for one, other in chosen:
            source[one], source[other] = other, one
        contract["rows"] = [row[:first] + rows[other][first:] for row, other in zip(rows, source)]
        if not Table.from_json(*ports, contract).problem():
            drawn = [row[:start] + drawn[other][start:] for row, other in zip(drawn, source)]
            return (title, groups, drawn, notes), contract


def measure(name: str, seed: int | None) -> dict:
    """Copies one table, and compares the copy with what the picture shows."""
    ports, contract = approved(name)
    before, model = Table.from_json(*ports, contract), Nemotron()
    with tempfile.TemporaryDirectory() as folder:
        picture = HERE / f"designs/{name}/table.png"
        if seed is not None:
            drawing, contract = exchanged(name, seed)
            picture = Path(folder) / "table.png"
            draw_table(picture, *drawing)
        right = Table.from_json(*ports, contract)
        try:
            reading = read_table(model, HERE / f"designs/{name}/{name}.sv", picture)
        except RuleError as error:
            return {"circuit": name, "seed": seed, "error": str(error), "cost": model.spent}
    after = reading.table
    voted = after.changed({(doubt.row, doubt.column): Cell(*doubt.votes[0][:2]) for doubt in reading.doubts})
    if len(after.rows) != len(right.rows) or len(after.columns) != len(right.columns):
        return {"circuit": name, "seed": seed, "error": "a table of another size", "cost": model.spent}
    places = [(r, c) for r, row in enumerate(right.rows) for c in range(len(row))]

    def differences(one: Table, other: Table) -> list[tuple[int, int]]:
        return [(r, c) for r, c in places if plain(one.rows[r][c].text) != plain(other.rows[r][c].text)]

    return {"circuit": name, "seed": seed, "cells": len(places), "exchanged": len(differences(before, right)),
            "vote": {"wrong": differences(voted, right), "same_contract": agrees(voted, right)},
            "alone": {"wrong": differences(after, right), "same_contract": agrees(after, right)},
            "doubts": [asdict(doubt) for doubt in reading.doubts], "not_compared": reading.unread, "cost": model.spent}


def agrees(table: Table, right: Table) -> bool:
    """Whether both tables give the same outputs for every input."""
    return not table.problem() and table.contract().expected() == right.contract().expected()


def summary(results: list[dict]) -> str:
    lines = ["| Table | Outputs | Cells | Wrong in the vote of the copies | Wrong after reading rows and formulas by themselves | "
             "Cells to check | Cost |", "|---|---|---|---|---|---|---|"]
    for result in results:
        kind = "as they are" if result["seed"] is None else f"exchanged in {2 * PAIRS} rows"
        if "error" in result:
            lines.append(f"| {result['circuit']} | {kind} | no usable copy: {result['error']} | | | | ${result['cost']:.3f} |")
            continue
        vote, rows = (f"{len(result[way]['wrong'])}, so the contract is {'right' if result[way]['same_contract'] else 'wrong'}"
                      for way in ("vote", "alone"))
        lines.append(f"| {result['circuit']} | {kind} | {result['cells']}, {result['exchanged']} of them exchanged | {vote} | "
                     f"{rows} | {len(result['doubts'])}, and {len(result['not_compared'])} rows | ${result['cost']:.3f} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", nargs="*", help=f"sample tables, all of them if none is given: {', '.join(TABLES)}")
    parser.add_argument("--exchanges", type=int, default=1, help="how many changed versions of each table to draw")
    args = parser.parse_args()
    if unknown := set(args.designs) - set(TABLES):
        parser.error(f"there is no sample table named {', '.join(unknown)}")
    jobs = [(name, seed) for name in args.designs or TABLES for seed in (None, *range(args.exchanges))]
    with ThreadPoolExecutor(4) as pool:  # each one sends up to 21 requests at a time
        results = list(pool.map(lambda job: measure(*job), jobs))
    (HERE / "results").mkdir(exist_ok=True)
    record = json.dumps({"model": MODEL, "results": results}, indent=1, ensure_ascii=False)
    (HERE / "results/compare_reading.json").write_text(record + "\n")
    print(summary(results))


if __name__ == "__main__":
    main()
