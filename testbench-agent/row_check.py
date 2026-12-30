"""Checks a copied table row by row.

When Nemotron sees the whole table of a part that it knows, it may write down what it expects instead of what is there. So it
also reads every line of the picture by itself, where nothing shows what to expect, and the two are compared.
"""
import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path

from openai import OpenAIError
from PIL import Image

from table import Cell, Doubt, Table
from token_factory import Nemotron, picture

DARK = 128  # a pixel below this is ink
MOST_TRIES = 5  # how often a line is read at most. Once is enough if it says the same as the table
SAME = str.maketrans({"−": "-", "–": "-", "×": "x", "⊕": "^", "≤": "<=", "≥": ">=", "≠": "!=",
                      "O": "0", "o": "0"})  # other ways to write a sign, and two that look the same

PROMPT = """The picture shows one line of a table. Copy the text of its cells from left to right, exactly as it is in the picture, and
separate the cells by |. Write a bar above something as ~ in front of it, with parentheses around more than one letter: ~A, ~(A B),
A ~B. Reply with only this one line."""


@dataclass
class Line:
    """A line of text in a picture, and what was read there each time."""
    image: Image.Image
    tries: list[str] = field(default_factory=list)


# --- Reading each line of a picture ----------------------------------------------------------------------

def lines_of(image: Image.Image) -> list[Image.Image]:
    """Cuts a picture into its lines of text, from top to bottom."""
    ink = image.convert("L").point(lambda level: 255 if level < DARK else 0)
    wide, high = ink.size
    across = bytearray(ink.transpose(Image.Transpose.TRANSPOSE).tobytes())  # column by column
    strokes = [(x * high + found.start(), len(found[0])) for x in range(wide)
               for found in re.finditer(rb"\xff+(?:\0{1,3}\xff+)*", bytes(across[x * high:(x + 1) * high]))]
    usual = Counter(length for _, length in strokes if length >= 6)
    if not usual:
        return []
    letter = usual.most_common(1)[0][0]  # the height of a letter
    for start, length in strokes:
        if length > 2.2 * letter:  # a vertical rule
            across[start:start + length] = bytes(length)
    clean = Image.frombytes("L", (high, wide), bytes(across)).transpose(Image.Transpose.TRANSPOSE).tobytes()
    lines: list[list[int]] = []  # [first row of pixels, the one after the last]
    for y in range(high):
        row = re.sub(rb"\xff{%d,}" % (8 * letter), lambda rule: bytes(len(rule[0])), clean[y * wide:(y + 1) * wide])
        if not any(row):
            continue
        if lines and y - lines[-1][1] <= letter * 0.35:  # such as a letter below its bar
            lines[-1][1] = y + 1
        else:
            lines.append([y, y + 1])
    lines = [line for line in lines if line[1] - line[0] > letter / 2]
    cuts = [0, *((one[1] + other[0]) // 2 for one, other in zip(lines, lines[1:])), high]
    return [image.crop((0, max(cuts[n], top - letter), wide, min(cuts[n + 1], bottom + letter)))
            for n, (top, bottom) in enumerate(lines)]


def read_lines(model: Nemotron, image: Path) -> list[Line]:
    lines = [Line(part) for part in lines_of(Image.open(image).convert("RGB"))]
    read(model, lines, 1, PROMPT)
    return lines


def read(model: Nemotron, lines: list[Line], times: int, prompt: str) -> None:
    def ask(line: Line) -> str:
        try:
            return model.ask([{"role": "user", "content": [picture(line.image), {"type": "text", "text": prompt}]}]).text.strip()
        except OpenAIError:  # such as too many requests. A row without an answer counts as one that can't be compared
            return ""

    jobs = [line for line in lines for _ in range(times)]
    with ThreadPoolExecutor(16) as pool:
        for line, text in zip(jobs, list(pool.map(ask, jobs))):
            line.tries.append(text)


def plain(text: str) -> str:
    """A text without what may differ between two copies of it: spaces, capitals, and ways to write a bar or a sign."""
    text = unicodedata.normalize("NFKD", text.translate(SAME)).replace("==", "=")
    text = re.sub(r"[\s`]+", "", re.sub("(.)[\u0304\u0305]", r"~\1", text)).lower()
    return re.sub(r"~\((.)\)", r"~\1", text)


# --- Comparing the lines with the table ------------------------------------------------------------------

def check_rows(model: Nemotron, table: Table, doubts: list[Doubt], copies: int,
               lines: list[Line]) -> tuple[Table, list[Doubt], dict[int, str]]:
    """Puts what the rows say by themselves into the table, and adds the cells where that differs to the cells in doubt.

    Also returns the rows that can't be compared, with what was read there.
    """
    rows = [[plain(cell.text) for cell in row] for row in table.rows]
    found, names = match(rows, lines)
    columns = len(rows[0]) + (names is not None)
    while again := [line for line, cells in found if line and cells is None and len(line.tries) < MOST_TRIES]:
        read(model, again, 2, f"{PROMPT} There are {columns} cells.")  # it can miscount a long run of the same letter
        found, names = match(rows, lines)

    unsure, changes = {(doubt.row, doubt.column): doubt for doubt in doubts}, {}
    for r, (_, cells) in enumerate(found):
        for c, text in enumerate(cells or ()):
            if text != rows[r][c]:
                old = table.rows[r][c]
                unsure.setdefault((r, c), Doubt(r, c, ((old.text, old.meaning, copies),)))
                changes[r, c] = cell_with(text, table, c) or old
            if (r, c) in unsure:
                unsure[r, c] = replace(unsure[r, c], alone=next(cell.text for row in table.rows for cell in row
                                                               if plain(cell.text) == text))
    changed = table.changed(changes)
    return (changed if changes and not changed.problem() else table, [unsure[place] for place in sorted(unsure)],
            {r: line.tries[0] if line else "" for r, (line, cells) in enumerate(found) if cells is None})


def not_in_table(table: Table, lines: list[Line]) -> list[str]:
    """Says what the picture has and the table doesn't, such as a row that contradicts another one.

    A copy may leave such a row out, because a table is only accepted if its rows agree.
    """
    rows, notes = [[plain(cell.text) for cell in row] for row in table.rows], []
    found, names = match(rows, lines)
    columns = len(rows[0]) + (names is not None)
    if names is not None:
        place = f"left of {table.columns[names].heading!r}" if names < len(table.columns) else "on the right"
        parts = [line.tries[0].split("|") for line, _ in found if line]
        texts = list(dict.fromkeys(part[names].strip() for part in parts if len(part) == columns))
        some = ", ".join(map(repr, texts[:3])) + ", and so on" * (len(texts) > 3)
        notes.append(f"The table leaves out the picture's column {place}{f', with {some}' if texts else ''}. "
                     "That is right only if it just names the rows.")
    numbers = {id(line): number for number, (line, _) in enumerate(found, 1) if line}
    known, last, above = {text for row in rows for text in row if text}, max(numbers.values(), default=0), 0
    for line in lines:
        above = numbers.get(id(line), above)  # the row of the table that is above this line
        tries = [answer.split("|") for answer in line.tries]
        cells = [cells_in([*map(plain, parts)], rows[0], known, names) for parts in tries]
        like_a_row = any(cells) or above and (above < last or columns in map(len, tries))  # a note below the table isn't
        if like_a_row and id(line) not in numbers and not any(one and list(one) in rows for one in cells):
            read = f"reads {line.tries[0]!r}" if line.tries[0] else "couldn't be read"
            notes.append(f"Not sure about the picture's line {f'below row {above}' if above else 'above row 1'}: "
                         f"it isn't in the table, and it {read}.")
    return notes


def match(rows: list[list[str]], lines: list[Line]) -> tuple[list[tuple[Line | None, list[str] | None]], int | None]:
    """Finds the line for each row and the cells that it has. Also returns the place of a column that only the
    picture has, with names for the rows.

    One try is enough for the cells if they are the same as the row's, and otherwise it takes two. Most tries have to agree,
    apart from those that can't be cut into cells, such as one that leaves out a cell.
    """
    texts = [[[plain(part) for part in answer.split("|")] for answer in line.tries] for line in lines]
    usual = [Counter("".join(parts) for parts in tries).most_common(1)[0][0] for tries in texts]
    places = aligned(["".join(row) for row in rows], usual)
    known = {text for row in rows for text in row if text}

    def cut(names: int | None) -> list[list[str] | None]:
        found = []
        for place, row in zip(places, rows):
            tries = [] if place is None else [cells_in(parts, row, known, names) for parts in texts[place]]
            votes = Counter(cells for cells in tries if cells)
            cells, count = votes.most_common(1)[0] if votes else ((), 0)
            found.append(list(cells) if count > votes.total() / 2 and (count > 1 or list(cells) == row) else None)
        return found

    found, names = cut(None), None
    if found.count(None) > len(rows) / 2:  # perhaps the picture has a column of names, which the table leaves out
        place, named = min(enumerate(map(cut, range(len(rows[0]) + 1))), key=lambda way: way[1].count(None))
        if named.count(None) < found.count(None):
            found, names = named, place
    return [(None if place is None else lines[place], cells) for place, cells in zip(places, found)], names


def aligned(rows: list[str], lines: list[str]) -> list[int | None]:
    """The line for each row, both from top to bottom, so that they are as alike as possible. A row may have none."""
    ways = [(0.0, ())] * (len(lines) + 1)  # by how many lines are used up
    for row in rows:
        further = [(0.0, (*ways[0][1], None))]
        for number, line in enumerate(lines):
            alike = 1 if row in line else SequenceMatcher(None, row, line, autojunk=False).ratio() / 2
            (before, chosen), (without, others) = ways[number], ways[number + 1]
            further.append(max((before + alike, (*chosen, number)), further[-1], (without, (*others, None)),
                               key=lambda way: way[0]))
        ways = further
    return list(ways[-1][1])


def cells_in(parts: list[str], row: list[str], known: set[str], names: int | None = None) -> tuple[str, ...] | None:
    """Cuts a line into as many cells as the row has. Each has to be a text that the table knows.

    The parts are what the answer had between its rules, which can leave some out. In front of the cell with the number in
    "names", one part may be anything. Of several ways to cut the line, it takes the one that is most like the row.
    """
    line, borders = "".join(parts), {len("".join(parts[:number])) for number in range(len(parts) + 1)}
    ways = {0: (0, ())}  # by how much of the line is used up: how many cells are like the row's, and the cells
    for number in range(len(row) + 1):
        if number == names:
            ways = {end: max(way for start, way in ways.items() if start in borders and start <= end)
                    for end in borders if any(start in borders and start <= end for start in ways)}
        if number < len(row):
            further: dict = {}
            for start, (alike, cells) in ways.items():
                for text in known:
                    if line.startswith(text, start):
                        way = alike + (text == row[number]), (*cells, text)
                        further[start + len(text)] = max(way, further.get(start + len(text), way))
            ways = further
    return ways[len(line)][1] if len(line) in ways else None


def cell_with(text: str, table: Table, column: int) -> Cell | None:
    """A cell of the table with this text, if it has only one meaning. The same column counts first."""
    for cells in ([row[column] for row in table.rows], [cell for row in table.rows for cell in row]):
        found = {cell.meaning: cell for cell in cells if plain(cell.text) == text}
        if found:
            return found.popitem()[1] if len(found) == 1 else None
    return None
