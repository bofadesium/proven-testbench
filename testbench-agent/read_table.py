"""Copies a function table from a picture, with Nemotron. It reads the picture several times, whole and line by line."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from openai import OpenAIError

from row_check import check_rows, plain, read_lines
from rules import RuleError, read_ports, uncommented
from table import Doubt, MissingMeanings, Table, merge
from token_factory import Nemotron, picture

PROMPT = """The picture shows the function table of a digital circuit. Copy the table for this SystemVerilog module.

{header}

Reply with one ```json block, such as
{{"notes": ["H = HIGH, L = LOW, X = don't care", "OFF makes every output LOW"],
 "columns": [{{"heading": "OE", "signal": "oe_n"}}, {{"heading": "S1", "signal": "sel[1]"}},
              {{"heading": "A, B", "signal": null}}, {{"heading": "Y", "signal": "y"}}],
 "rows": [["L", "H", "A > B", "A plus B"],
          ["H", "X", "X", "OFF"]],
 "meanings": {{"H": "1", "L": "0", "X": "x", "A > B": "a > b", "A plus B": "a + b", "OFF": "4'b0000"}}}}

- "notes" has the text around the table that says how to read it. Copy it first, and follow it in "meanings".
- "columns" lists the table's columns from left to right: the heading, and the port or the bit of a port that it stands
  for. Give null where the cells are conditions instead of levels. Leave out a column that only names or numbers the rows.
  Where a heading limits an output's column to a mode, such as "M = H", add "when": "m == 1" to that column. An output
  may then have a column for each mode.
- "rows" lists the rows from top to bottom, with the text of every cell as it is in the picture. Write a bar above
  something as ~ in front of it, with parentheses around more than one letter: ~A, ~(A B), A ~B. Go through each row
  cell by cell. Take everything from the picture, also where it differs from similar parts that you know.
- "meanings" says once what each different text in "rows" means, also for simple ones such as "A": x for don't care, or
  else a SystemVerilog expression over the module's inputs, with the module's own names. It may use numbers, bit
  selects such as a[3:1], {{a, b}}, $signed(a), and the operators ! ~ - + & ^ | << >> == != < <= > >= && ||. Nothing
  else is allowed, such as ?: or functions. Ports are unsigned, so write $signed(a) wherever a is a two's complement
  number that may be negative and the sign matters, as in $signed(a) + $signed(b) > 7, which adds without losing a carry.
- Where the same text means something else in different rows, write those cells as {{text: meaning}} instead, such as
  {{"1 if too large": "a + b > 9"}} in one row and {{"1 if too large": "a - b > 9"}} in another.
- An expression in an output's column has to give the exact value of that output.
- The comments in the module say how its ports match the names in the picture. A port that ends in _n is the same
  signal as the name with a bar, with the same level: L is 0 and H is 1."""

EXAMPLE = """The picture shows the function table of a digital circuit with this SystemVerilog header:

{header}

Take the row with {row}. The inputs are {inputs}. What is {output} then, going by the table and the notes around it?
Reply with only the value, as a decimal number from 0 to {most}."""


@dataclass
class Reading:
    table: Table
    doubts: list[Doubt]  # the cells that weren't always read in the same way
    copies: int  # how many copies were compared
    unread: dict[int, str]  # the rows that couldn't be compared with their line of the picture, and what was read there


def header_of(source: str) -> str:
    """The module's ports with their comments, without its body."""
    found = re.search(r"\bmodule\b.*?\)\s*;", uncommented(source), re.S)
    return source[found.start():found.end()]


def read_once(model: Nemotron, circuit: Path, image: Path, attempts: int = 4, effort: str = "medium") -> Table:
    """Asks until the table can be used: it covers every input, and no two rows disagree."""
    source = circuit.read_text()
    name, inputs, outputs = read_ports(source)
    prompt = PROMPT.format(header=header_of(source))
    messages = [{"role": "user", "content": [picture(image), {"type": "text", "text": prompt}]}]
    data, asked = None, []
    for _ in range(attempts):
        reply = model.ask(messages, effort)
        try:
            answer = json_in(reply.text)
            if asked:  # this answer only adds meanings to the table before it
                data["meanings"] = {**data["meanings"], **answer.get("meanings", answer)}
            else:
                data = answer
            asked = []
            table = Table.from_json(name, inputs, outputs, data)
            problem = table.contract().problem()
        except MissingMeanings as error:
            problem, asked = str(error), error.texts
        except RuleError as error:
            problem = str(error)
        if not problem:
            return table
        again = ("Send one ```json block with an object that gives the meaning of only these texts: "
                 + json.dumps(asked) if asked else
                 "Look at the picture again, and send the whole table again, corrected.")
        messages += [{"role": "assistant", "content": reply.text},
                     {"role": "user", "content": f"That can't be right: {problem}. {again}"}]
    raise RuleError(f"no usable table after {attempts} answers: {problem}")


def read_table(model: Nemotron, circuit: Path, image: Path, copies: int = 5) -> Reading:
    """Copies the table several times at once, and takes the most common reading of every cell.

    What a row says when it is read by itself counts more than the copies. So does a meaning that fits worked examples.
    """
    def attempt(_):
        try:
            return read_once(model, circuit, image)
        except RuleError as error:
            return error

    with ThreadPoolExecutor(copies + 1) as pool:
        lines = pool.submit(read_lines, model, image)
        answers = list(pool.map(attempt, range(copies)))
    tables = [answer for answer in answers if isinstance(answer, Table)]
    if not tables:
        raise answers[0]
    table, doubts, used = merge(tables)
    table, doubts, unread = check_rows(model, table, doubts, used, lines.result())
    table, doubts = work_out(model, circuit, image, table, doubts)
    if problem := table.problem():
        raise RuleError(f"the copies differ too much: {problem}")
    return Reading(table, doubts, used, unread)


def work_out(model: Nemotron, circuit: Path, image: Path, table: Table, doubts: list[Doubt]) -> tuple[Table, list[Doubt]]:
    """Settles which meaning is right where the copies give the same text several ones.

    Nemotron is better at an example than at a formula, so it says what the output is for inputs on which the meanings differ.
    """
    header, shown = header_of(circuit.read_text()), picture(image)

    def ask(doubt: Doubt, values: dict[str, int]) -> str:
        _, high, low = table.places[doubt.column]
        prompt = EXAMPLE.format(
            header=header, output=table.columns[doubt.column].signal, most=2 ** (high - low + 1) - 1,
            row=", ".join(f"{column.heading}: {cell.text}" for column, cell in zip(table.columns, table.rows[doubt.row])),
            inputs=", ".join(f"{name} = {value}" for name, value in values.items()))
        try:
            return model.ask([{"role": "user", "content": [shown, {"type": "text", "text": prompt}]}]).text.strip()
        except OpenAIError:
            return ""

    def settle(doubt: Doubt) -> Doubt:
        text, place = plain(table.rows[doubt.row][doubt.column].text), table.places[doubt.column]
        meanings = [meaning for other, meaning, _ in doubt.votes if plain(other) == text]
        if len(meanings) < 2 or not place or place[0] not in table.outputs:
            return doubt
        examples = table.examples(doubt.row, doubt.column, meanings)
        answers = [ask(doubt, values) for values, _ in examples]
        fits = [sum(answer == str(results[n]) for answer, (_, results) in zip(answers, examples)) for n in range(len(meanings))]
        best = max(fits)
        return replace(doubt, fits=meanings[fits.index(best)]) if best > len(examples) / 2 and fits.count(best) == 1 else doubt

    with ThreadPoolExecutor(16) as pool:
        settled = list(pool.map(settle, doubts))
    changes = {(doubt.row, doubt.column): replace(table.rows[doubt.row][doubt.column], meaning=doubt.fits)
               for doubt in settled if doubt.fits}
    changed = table.changed(changes)
    return (changed, settled) if changes and not changed.problem() else (table, doubts)


def json_in(text: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    try:
        data = json.loads(blocks[-1] if blocks else text)
    except json.JSONDecodeError as error:
        raise RuleError(f"the answer is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise RuleError("the answer is not a JSON object")
    return data
