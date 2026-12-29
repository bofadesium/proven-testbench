"""A function table, copied cell by cell, with what its columns and cells mean. A person can compare it with the picture."""
import random
import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from rules import Contract, Port, RuleError, evaluate, parse, width

DONT_CARE = "x"
MOST_SAMPLES = 4096  # inputs on which two expressions are compared


@dataclass(frozen=True)
class Column:
    heading: str  # as in the picture
    signal: str | None  # the port, or the bits of a port, that it stands for. None if its cells are conditions
    when: str | None = None  # the condition under which an output's column applies, such as m == 1


@dataclass(frozen=True)
class Cell:
    text: str  # as in the picture
    meaning: str  # an expression over the inputs, or DONT_CARE


@dataclass(frozen=True)
class Doubt:
    """A cell that was read in different ways."""
    row: int
    column: int
    votes: tuple  # of (text, meaning, number of copies), with the most common one first
    alone: str | None = None  # what is there when the row or the cell is read by itself
    fits: str | None = None  # the meaning that fits examples, where the same text was given several meanings
    asked: tuple = ()  # of (meaning, number of times), when Nemotron was asked only for the meanings of the texts
    sure: bool = False  # whether enough of those answers agree, so that no examples are needed


class MissingMeanings(RuleError):
    """The table has texts whose meaning isn't given."""

    def __init__(self, texts: list[str]):
        super().__init__(f'"meanings" leaves out {", ".join(map(repr, texts))}')
        self.texts = texts


class Table:
    def __init__(self, name: str, inputs: list[Port], outputs: list[Port], columns: list[Column],
                 rows: list[list[Cell]]):
        self.name, self.inputs, self.outputs, self.columns = name, inputs, outputs, columns
        self.ports = {port.name: port for port in inputs}
        everything = {port.name: port for port in [*inputs, *outputs]}
        self.places = [self._place(column, everything) for column in columns]  # (port, high, low), or None
        self.modes = list(dict.fromkeys(column.when for column, place in zip(columns, self.places)
                                        if place and place[0] in outputs))  # most tables have only one, which is None
        for mode in self.modes:
            for port in outputs:
                bits = sorted(bit for column, place in zip(columns, self.places)
                              if place and place[0] == port and column.when == mode
                              for bit in range(place[2], place[1] + 1))
                if bits != list(range(port.bits)):
                    raise RuleError(f"the columns have to give every bit of {port.name} once"
                                    f"{f' when {mode}' if mode else ''}, but they give {bits}")
        for number, row in enumerate(rows, 1):
            if len(row) != len(columns):
                raise RuleError(f"row {number} has {len(row)} cells, and there are {len(columns)} columns")
        if not rows:
            raise RuleError("the table has no rows")
        self.rows = [[self._level(cell, place) for cell, place in zip(row, self.places)] for row in rows]

    @staticmethod
    def _level(cell: Cell, place: tuple | None) -> Cell:
        """Binary digits in a column of as many bits are a level, whatever else was said about them."""
        if not place or not re.fullmatch(f"[01]{{{place[1] - place[2] + 1}}}", cell.text):
            return cell
        return Cell(cell.text, cell.text if len(cell.text) == 1 else f"{len(cell.text)}'b{cell.text}")

    @staticmethod
    def _place(column: Column, everything: dict[str, Port]) -> tuple | None:
        if column.signal is None:
            return None
        e = parse(column.signal, everything)
        if e[0] == "port":
            return everything[e[1]], everything[e[1]].bits - 1, 0
        if e[0] == "bits":
            return everything[e[1][1]], e[2], e[3]
        raise RuleError(f"column {column.heading!r} has to stand for a port or for bits of one, not {column.signal!r}")

    @classmethod
    def from_json(cls, name: str, inputs: list[Port], outputs: list[Port], data: dict) -> "Table":
        """Reads {"columns": [{"heading", "signal", "when"}], "rows": [[cell]], "meanings": {text: meaning}}.

        A cell is its text. Where the same text means something else in another row, it is {text: meaning} instead.
        """
        ports = {port.name: port for port in [*inputs, *outputs]}
        try:
            columns = [Column(str(column["heading"]), port_names(column["signal"], ports),
                              port_names(column.get("when"), ports)) for column in data["columns"]]
            usual = {str(text): meaning for text, meaning in data["meanings"].items()}
            cells = [[next(iter(cell.items())) if isinstance(cell, dict) else (str(cell), usual.get(str(cell)))
                      for cell in row] for row in data["rows"]]
            rows = [[Cell(text, port_names(meaning, ports)) for text, meaning in row] for row in cells]
        except (KeyError, TypeError, AttributeError, StopIteration) as error:
            raise RuleError(f'the answer needs "columns", "rows" and "meanings" as in the example: {error!r}') from error
        names = [number for number, column in enumerate(columns) if column.signal is None and not any(
            is_expression(row[number].meaning, inputs) for row in rows if number < len(row))]
        table = cls(name, inputs, outputs, [column for number, column in enumerate(columns) if number not in names],
                    [[cell for number, cell in enumerate(row) if number not in names] for row in rows])
        missing = [cell.text for row in table.rows for cell in row if cell.meaning is None]
        if not missing and table.contract().problem():  # perhaps because a column was wrongly taken for names
            missing = [row[number].text for row in rows for number in names if row[number].meaning is None]
        if missing:
            raise MissingMeanings(sorted(set(missing)))
        return table

    def meanings(self) -> dict[str, dict[str, list[int]]]:
        """For every text, the rows in which it has each of its meanings."""
        found: dict = {}
        for number, row in enumerate(self.rows, 1):
            for cell in row:
                rows = found.setdefault(cell.text, {}).setdefault(cell.meaning, [])
                if number not in rows:
                    rows.append(number)
        return found

    def to_json(self) -> dict:
        usual = {text: max(meanings, key=lambda meaning: len(meanings[meaning]))
                 for text, meanings in self.meanings().items()}
        return {"columns": [{"heading": column.heading, "signal": column.signal}
                            | ({"when": column.when} if column.when else {}) for column in self.columns],
                "rows": [[cell.text if cell.meaning == usual[cell.text] else {cell.text: cell.meaning} for cell in row]
                         for row in self.rows],
                "meanings": usual}

    def changed(self, cells: dict[tuple[int, int], Cell]) -> "Table":
        """The table with other cells in some places, given as (row, column)."""
        return Table(self.name, self.inputs, self.outputs, self.columns, [
            [cells.get((r, c), cell) for c, cell in enumerate(row)] for r, row in enumerate(self.rows)])

    # --- To rules ----------------------------------------------------------------------------------------

    def problem(self) -> str | None:
        """Why the table can't be a contract, such as two rows that disagree."""
        try:
            return self.contract().problem()
        except RuleError as error:
            return str(error)

    def examples(self, row: int, column: int, meanings: list[str]) -> list[tuple[dict[str, int], list[int]]]:
        """Inputs to which a row applies and on which the meanings of an output differ, with what each of them gives.

        There are as many as meanings, and together they tell apart as many of the meanings as possible.
        """
        when = parse(self._when(row + 1, self.rows[row], self.columns[column].when), self.ports)
        bits = self.places[column][1] - self.places[column][2] + 1
        trees, found, chosen = [parse(meaning, self.ports) for meaning in meanings], [], []
        for values in samples_of(self.inputs):
            if evaluate(when, values, self.ports):
                results = [evaluate(tree, values, self.ports, bits) % 2 ** bits for tree in trees]
                if len(set(results)) > 1:
                    found.append((values, results))
        while found and len(chosen) < len(meanings):
            chosen.append(max(found, key=lambda example: len(set(zip(*(results for _, results in chosen), example[1])))))
            found.remove(chosen[-1])
        return chosen

    def contract(self) -> Contract:
        """One rule for each row, or for each row and mode."""
        return Contract(self.name, self.inputs, self.outputs, [
            {"when": self._when(number, row, mode), "then": {port.name: self._then(number, row, mode, port)
                                                             for port in self.outputs}}
            for mode in self.modes for number, row in enumerate(self.rows, 1)])

    def _constant(self, meaning: str) -> int | None:
        e = parse(meaning, self.ports)
        return e[1] if e[0] == "number" else None

    def _when(self, number: int, row: list[Cell], mode: str | None) -> str:
        conditions, levels = [mode] if mode else [], {}
        for cell, column, place in zip(row, self.columns, self.places):
            if cell.meaning == DONT_CARE or place and place[0] in self.outputs:
                continue
            if place is None:
                conditions.append(cell.meaning)
                continue
            port, high, low = place
            value = self._constant(cell.meaning)
            if value is None or value >= 2 ** (high - low + 1):
                raise RuleError(f"row {number}, column {column.heading!r}: an input has to be a level or don't care, "
                                f"not {cell.meaning!r}. A column of conditions has null as its signal")
            for bit in range(low, high + 1):
                if levels.setdefault(port, {}).setdefault(bit, value >> bit - low & 1) != value >> bit - low & 1:
                    raise RuleError(f"row {number} gives {port.name}[{bit}] two values")
        for port, bits in levels.items():
            for high, low in runs(bits):
                value = "".join(str(bits[bit]) for bit in range(high, low - 1, -1))
                whole = high - low + 1 == port.bits
                name = port.name if whole else f"{port.name}[{high}]" if high == low else f"{port.name}[{high}:{low}]"
                conditions.append(f"{name} == {value}" if len(value) == 1 else f"{name} == {len(value)}'b{value}")
        return " && ".join(f"({one})" if "||" in one else one for one in conditions) or "1"

    def _then(self, number: int, row: list[Cell], mode: str | None, port: Port) -> str:
        parts = sorted(((place[1], place[2], cell.meaning, column) for cell, column, place
                        in zip(row, self.columns, self.places) if place and place[0] == port and column.when == mode),
                       key=lambda part: -part[0])
        values = []
        for high, low, meaning, column in parts:
            if meaning == DONT_CARE:
                raise RuleError(f"row {number}, column {column.heading!r}: an output can't be don't care")
            values.append((high - low + 1, self._constant(meaning), meaning))
        if len(values) == 1 and values[0][1] is None:
            return values[0][2]
        if all(value is not None for _, value, _ in values):
            for bits, value, meaning in values:
                if value >= 2 ** bits:
                    raise RuleError(f"row {number}: {meaning} doesn't fit in {bits} bits of {port.name}")
            text = "".join(f"{value:0{bits}b}" for bits, value, _ in values)
            return text if port.bits == 1 else f"{port.bits}'b{text}"
        for bits, value, meaning in values:
            if value is None and width(parse(meaning, self.ports), self.ports) != bits:
                raise RuleError(f"row {number}: {meaning!r} doesn't have {bits} bits, as its place in {port.name} does")
        return "{" + ", ".join(meaning if value is None else f"{bits}'d{value}" for bits, value, meaning in values) + "}"

    # --- For a person ------------------------------------------------------------------------------------

    def markdown(self, doubts: list[Doubt] = (), unread: Collection[int] = ()) -> str:
        """The table in the layout of the picture.

        A question mark follows a cell that was read in different ways, and the number of a row that couldn't be compared.
        """
        unsure = {(doubt.row, doubt.column) for doubt in doubts}
        lines = ["| Row | " + " | ".join(column.heading for column in self.columns) + " |",
                 "|---" * (len(self.columns) + 1) + "|",
                 "| | " + " | ".join((f"`{column.signal}`" if column.signal else "")
                                     + (f" when `{column.when}`" if column.when else "") for column in self.columns) + " |"]
        for r, row in enumerate(self.rows):
            number = f"**{r + 1}** ?" if r in unread else r + 1
            lines.append(f"| {number} | " + " | ".join(f"**{cell.text}** ?" if (r, c) in unsure else cell.text
                                                       for c, cell in enumerate(row)) + " |")
        lines += ["", "What the cells mean:"]
        for text, meanings in self.meanings().items():
            if set(meanings) <= {text, f"{len(text)}'b{text}"}:
                continue
            shown = [("don't care" if meaning == DONT_CARE else f"`{meaning}`")
                     + (f" in row {', '.join(map(str, rows))}" if len(meanings) > 1 else "")
                     for meaning, rows in meanings.items()]
            lines.append(f"- {text} is {', and '.join(shown)}")
        return "\n".join(lines)


def port_names(text, ports: dict[str, Port]) -> str | None:
    """Corrects upper and lower case in the names of ports, where only one port can be meant."""
    if text is None:
        return None
    same = {name.lower(): [other for other in ports if other.lower() == name.lower()] for name in ports}
    return re.sub(r"(?<![\w'$])[A-Za-z_]\w*", lambda name: name[0] if name[0] in ports or len(
        same.get(name[0].lower(), [])) != 1 else same[name[0].lower()][0], str(text))


def is_expression(meaning: str | None, inputs: list[Port]) -> bool:
    try:
        return meaning is not None and bool(parse(meaning, {port.name: port for port in inputs}))
    except RuleError:
        return False


def runs(bits) -> list[tuple[int, int]]:
    """Groups bit numbers into unbroken (high, low) ranges, highest first."""
    found = []
    for bit in sorted(bits, reverse=True):
        if found and found[-1][1] == bit + 1:
            found[-1] = (found[-1][0], bit)
        else:
            found.append((bit, bit))
    return found


# --- Several readings of the same picture ----------------------------------------------------------------

def sense(e: str, table: Table, samples: list[dict], bits: int = 0) -> tuple:
    """What an expression gives on the sample inputs, so that two ways to write the same thing count as one."""
    tree = parse(e, table.ports)
    if not bits:
        return tuple(evaluate(tree, values, table.ports) != 0 for values in samples)
    return tuple(evaluate(tree, values, table.ports, bits) % 2 ** bits for values in samples)


def samples_of(inputs: list[Port]) -> list[dict[str, int]]:
    """Every input if there aren't too many, and otherwise a random choice of them."""
    total, samples = sum(port.bits for port in inputs), []
    for number in random.Random(0).sample(range(2 ** total), min(2 ** total, MOST_SAMPLES)):
        values = {}
        for port in inputs:
            values[port.name], number = number % 2 ** port.bits, number >> port.bits
        samples.append(values)
    return samples


def merge(tables: list[Table]) -> tuple[Table, list[Doubt], int]:
    """Takes the most common reading of every cell. Also returns the cells in doubt, and how many readings it used.

    Readings with other columns or another number of rows than most of them are left out.
    """
    samples, known = samples_of(tables[0].inputs), {}

    def meaning(table, e, bits=0):
        if e in (None, DONT_CARE):
            return None
        if (e, bits) not in known:
            known[e, bits] = sense(e, table, samples, bits)
        return known[e, bits]

    def shape(table):
        return (len(table.rows), tuple((place, meaning(table, column.when))
                                       for column, place in zip(table.columns, table.places)))

    usual = Counter(map(shape, tables)).most_common(1)[0][0]
    tables = [table for table in tables if shape(table) == usual]
    first, rows, doubts = tables[0], [], []
    for r in range(len(first.rows)):
        row = []
        for c, place in enumerate(first.places):
            votes: dict = {}
            for table in tables:
                cell = table.rows[r][c]
                votes.setdefault(meaning(table, cell.meaning, place[1] - place[2] + 1 if place else 0), []).append(cell)
            ranked = sorted(votes.values(), key=len, reverse=True)
            row.append(ranked[0][0])
            if len(ranked) > 1:
                doubts.append(Doubt(r, c, tuple((cells[0].text, cells[0].meaning, len(cells)) for cells in ranked)))
        rows.append(row)
    return Table(first.name, first.inputs, first.outputs, first.columns, rows), doubts, len(tables)
