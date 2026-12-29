"""Checks the cells of a copied table that hold more than a level, each in a picture of its own.

In a formula such as A B, a short bar above one letter is easily misread as a bar above both, in the whole table and in a row by
itself. So each such cell is cut out and enlarged, with a letter below a bar moved away from its neighbours. What is there then
counts more than the row and the copies. If any of these cells is in doubt, Nemotron is also asked what the texts mean, now that
it doesn't have to copy the table at the same time.
"""
import json
import re
from collections import Counter
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from openai import OpenAIError
from PIL import Image

from row_check import DARK, Line, cell_with, match, plain
from rules import RuleError
from table import DONT_CARE, Cell, Doubt, Table, port_names, samples_of, sense
from token_factory import Nemotron, json_in, picture

ASKED = 5  # how often Nemotron is asked for the meanings
SURE = 4  # how many of those answers count more than the copies and examples. Fewer do if most copies say the same
LETTER = 45  # pixels, the height of a letter after a cell was enlarged

EXPRESSION = """x for don't care, or
  else a SystemVerilog expression over the module's inputs, with the module's own names. It may use numbers, bit
  selects such as a[3:1], {{a, b}}, $signed(a), and the operators ! ~ - + & ^ | << >> == != < <= > >= && ||. Nothing
  else is allowed, such as ?: or functions. Ports are unsigned, so write $signed(a) wherever a is a two's complement
  number that may be negative and the sign matters, as in $signed(a) + $signed(b) > 7, which adds without losing a carry."""

PROMPT = """The picture shows one cell of a table, enlarged. Copy its text exactly as it is in the picture. A bar is a horizontal line above
letters. It inverts only the letters that it is above, so look at where each bar starts and where it ends. Write the bar as ~ in
front of what is under it, with parentheses around more than one letter: ~A B has a bar only above the A, A ~B only above the B,
and ~(A B) above both. Reply with only the text of the cell."""

MEANINGS = """The picture shows the function table of a digital circuit with this SystemVerilog header:

{header}

These are texts from the cells of the table, with ~ in front of what has a bar above it in the picture:
{texts}

What does each of them mean? Follow the notes around the table, which may say what a sign stands for. Reply with one ```json block, an
object with the meaning of each text, such as {{"X": "x", "A > B": "a > b", "OFF": "4'b0000"}}.

A meaning is {expression}"""


@dataclass
class Glyph:
    """Ink that belongs together, such as a letter with the bar above it. All numbers are pixels."""
    left: int
    top: int
    right: int
    bottom: int
    bars: tuple["Glyph", ...] = ()


# --- Cutting a line into its cells -----------------------------------------------------------------------

def strokes(image: Image.Image) -> list[Glyph]:
    """The separate pieces of ink in a picture, from left to right."""
    wide, high = image.size
    ink = image.convert("L").point(lambda level: 255 if level < DARK else 0).tobytes()
    found: list[Glyph] = []
    before: list[tuple[int, int, Glyph]] = []  # the runs of ink in the row of pixels above
    for y in range(high):
        now = []
        for run in re.finditer(rb"\xff+", ink[y * wide:(y + 1) * wide]):
            piece = Glyph(run.start(), y, run.end(), y + 1)
            for start, end, other in before + now:
                if start <= run.end() and end >= run.start() and other is not piece:  # corners count as well
                    piece.left, piece.top = min(piece.left, other.left), min(piece.top, other.top)
                    piece.right, piece.bottom = max(piece.right, other.right), max(piece.bottom, other.bottom)
                    before = [(a, b, piece if one is other else one) for a, b, one in before]
                    now = [(a, b, piece if one is other else one) for a, b, one in now]
                    found = [one for one in found if one is not other]
            found.append(piece)
            now.append((run.start(), run.end(), piece))
        before = now
    return sorted(found, key=lambda piece: piece.left)


def cells_of(line: Image.Image) -> list[tuple[Image.Image, bool]]:
    """Cuts a line into its cells, enlarged. It also says which ones have only one sign and no bar, such as H."""
    wide, high = line.size
    ink = [piece for piece in strokes(line) if piece.left > 0 and piece.top > 0 and piece.right < wide and piece.bottom < high
           and piece.right - piece.left < 3 * high]  # without the rules, which reach the edge or are long
    if not ink:
        return []
    letter = max(piece.bottom - piece.top for piece in ink)
    glyphs: list[Glyph] = []
    for piece in ink:
        last = glyphs[-1] if glyphs else None
        shared = min(last.right, piece.right) - piece.left if last else 0
        if not last or shared <= 0.3 * min(piece.right - piece.left, last.right - last.left):
            glyphs.append(piece)
            continue
        bars = last.bars
        for one, other in ((last, piece), (piece, last)):
            if one.bottom <= other.top and one.bottom - one.top <= letter / 4 and one.right - one.left >= letter / 3:  # not a dot
                bars += (one,)
        glyphs[-1] = Glyph(last.left, min(last.top, piece.top), max(last.right, piece.right), max(last.bottom, piece.bottom), bars)
    cells = [[glyphs[0]]]
    for last, glyph in zip(glyphs, glyphs[1:]):
        if glyph.left - last.right > letter:
            cells.append([])
        cells[-1].append(glyph)
    return [(enlarged(line, cell, letter), len(cell) == 1 and not cell[0].bars and cell[0].right - cell[0].left <= letter)
            for cell in cells]


def enlarged(line: Image.Image, cell: list[Glyph], letter: int) -> Image.Image:
    """A picture of one cell. It has more room beside a letter with a bar, so that the bar clearly belongs to that letter."""
    top, bottom, room = min(glyph.top for glyph in cell), max(glyph.bottom for glyph in cell), letter
    parts, x = [], room
    for n, glyph in enumerate(cell):
        around = cell[max(n - 1, 0):n] + cell[n + 1:n + 2]
        if n:
            gap = max(glyph.left - cell[n - 1].right, 0)
            x += max(gap, room) if glyph.bars or cell[n - 1].bars else gap
        part = line.crop((glyph.left, top, glyph.right, bottom))
        for bar in (bar for other in around for bar in other.bars):  # one that reaches over this letter would look like a dot
            part.paste("white", (bar.left - glyph.left, bar.top - top - 1, bar.right - glyph.left, bar.bottom - top + 1))
        parts.append((x, part))
        x += glyph.right - glyph.left
    image = Image.new("RGB", (x + room, bottom - top + 2 * room), "white")
    for x, part in parts:
        image.paste(part, (x, room))
    scale = LETTER / letter
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)


# --- Comparing the cells with the table ------------------------------------------------------------------

def check_cells(model: Nemotron, header: str, image: Path, table: Table, doubts: list[Doubt], copies: int, unread: dict[int, str],
                lines: list[Line]) -> tuple[Table, list[Doubt], dict[int, str]]:
    """Puts what the cells say by themselves into the table. It returns the same as check_rows."""
    pictures = pictures_of(table, unread, lines)
    unsure, new = {(doubt.row, doubt.column): doubt for doubt in doubts}, {}
    texts = read_cells(model, pictures, table, unsure)
    for (r, c), text in texts.items():
        old = table.rows[r][c]
        if text is None or plain(text) != plain(old.text):
            unsure.setdefault((r, c), Doubt(r, c, ((old.text, old.meaning, copies),)))
        if text and plain(text) != plain(old.text):
            new[r, c] = text
        if text and (r, c) in unsure:
            unsure[r, c] = replace(unsure[r, c], alone=text)
    key, clear = senses(table), {}  # what each text means in the cells where the copies agree
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row):
            if (r, c) not in unsure:
                clear.setdefault(plain(cell.text), set()).add(key(cell.meaning, c))
    formulas = {place: new.get(place, table.rows[place[0]][place[1]].text) for place in texts
                if not table.places[place[1]] or table.places[place[1]][0] in table.outputs}
    formulas = {place: text for place, text in formulas.items()
                if len(clear.get(plain(text), ())) < 2}  # otherwise it depends on the row
    asked = ask_meanings(model, header, image, table, formulas) if any(place in unsure for place in formulas) else {}
    table = with_texts(table, unsure, new, asked, copies, key)
    left = {r: line for r, line in unread.items() if not all(texts.get((r, c)) for c in range(len(table.columns)))}
    return table, [unsure[place] for place in sorted(unsure)], left


def pictures_of(table: Table, unread: Collection[int], lines: list[Line]) -> dict[tuple[int, int], Image.Image]:
    """The cells to read, by row and column: all in the rows that couldn't be compared, and otherwise those with more than
    one sign."""
    found, names = match([[plain(cell.text) for cell in row] for row in table.rows], lines)
    pictures = {}
    for r, (line, _) in enumerate(found):
        cells = cells_of(line.image) if line else []
        if names is not None and len(cells) == len(table.columns) + 1:
            del cells[names]
        if len(cells) == len(table.columns):
            pictures |= {(r, c): image for c, (image, single) in enumerate(cells) if r in unread or not single}
    return pictures


def read_cells(model: Nemotron, pictures: dict[tuple[int, int], Image.Image], table: Table,
               unsure: Collection[tuple[int, int]]) -> dict[tuple[int, int], str | None]:
    """What each cell says. One reading is enough if the cell isn't in doubt and the reading is the same as in the table.
    Otherwise two of three have to agree, or it is None."""
    def ask(place: tuple[int, int]) -> str:
        content = [picture(pictures[place], 0), {"type": "text", "text": PROMPT}]
        try:
            return model.ask([{"role": "user", "content": content}], "off").text.strip()
        except OpenAIError:
            return ""

    with ThreadPoolExecutor(16) as pool:
        texts = dict(zip(pictures, pool.map(ask, pictures)))
        again = [(r, c) for (r, c), text in texts.items()
                 if (r, c) in unsure or plain(text) != plain(table.rows[r][c].text)]
        more = list(pool.map(ask, again * 2))
    for place, *others in zip(again, more, more[len(again):]):
        tries = [texts[place], *others]
        text, count = Counter(map(plain, tries)).most_common(1)[0]
        texts[place] = next(one for one in tries if plain(one) == text) if text and count > 1 else None
    return texts


def ask_meanings(model: Nemotron, header: str, image: Path, table: Table,
                 texts: dict[tuple[int, int], str]) -> dict[str, list[str]]:
    """The meanings that Nemotron gives to these texts, by the plain form of each. Only those that can be used are in it."""
    different = {plain(text): text for text in texts.values()}
    listed = json.dumps(list(different.values()), ensure_ascii=False)
    prompt = MEANINGS.format(header=header, texts=listed, expression=EXPRESSION.format())

    def ask(_) -> dict:
        try:
            return json_in(model.ask([{"role": "user", "content": [picture(image), {"type": "text", "text": prompt}]}]).text)
        except (OpenAIError, RuleError):
            return {}

    with ThreadPoolExecutor(ASKED) as pool:
        answers = list(pool.map(ask, range(ASKED)))
    found: dict = {text: [] for text in different}
    for answer in answers:
        for text, meaning in answer.items():
            if plain(text) in found:
                found[plain(text)].append(port_names(meaning, table.ports))
    return found


def senses(table: Table) -> Callable[[str, int], tuple | None]:
    """A function that gives the same for two ways to write the same meaning in a column. For don't care it gives None."""
    samples, known = samples_of(table.inputs), {}

    def key(meaning: str, column: int) -> tuple | None:
        place = table.places[column]
        bits = place[1] - place[2] + 1 if place else 0
        if meaning != DONT_CARE and (meaning, bits) not in known:
            known[meaning, bits] = sense(meaning, table, samples, bits)
        return known.get((meaning, bits))

    return key


def with_texts(table: Table, unsure: dict[tuple[int, int], Doubt], new: dict[tuple[int, int], str], asked: dict[str, list[str]],
               copies: int, key: Callable[[str, int], tuple | None]) -> Table:
    """The table with the new texts, and with the meanings on which most answers agree. Other meanings become a doubt."""
    changes = {}
    for r, row in enumerate(table.rows):
        for c, old in enumerate(row):
            text, place, votes = new.get((r, c), old.text), table.places[c], {}
            if not place or place[0] in table.outputs:
                for meaning in asked.get(plain(text), ()):
                    try:
                        votes.setdefault(key(meaning, c), []).append(meaning)
                    except (RuleError, TypeError):
                        continue
            ranked = sorted(votes.items(), key=lambda vote: -len(vote[1]))
            given: Counter = Counter()  # what the copies say that this text means
            for other, meaning, count in unsure[r, c].votes if (r, c) in unsure else ((old.text, old.meaning, copies),):
                if plain(other) == plain(text):
                    given[key(meaning, c)] += count
            top = len(ranked[0][1]) if ranked else 0
            sure = top >= SURE or top > ASKED / 2 and bool(given) and given.most_common(1)[0][0] == ranked[0][0]
            if (r, c) in new:
                cell = Cell(text, ranked[0][1][0]) if ranked else cell_with(plain(text), table, c)
                if cell:
                    changes[r, c] = cell
            elif sure and key(old.meaning, c) != ranked[0][0]:
                changes[r, c] = replace(old, meaning=ranked[0][1][0])
            others = tuple((meanings[0], len(meanings)) for way, meanings in (ranked[:1] if sure else ranked) if way not in given
                           or sure and (r, c) in unsure)
            if others:
                doubt = unsure.get((r, c)) or Doubt(r, c, ((old.text, old.meaning, copies),))
                unsure[r, c] = replace(doubt, asked=others, sure=sure)
    changed = table.changed(changes)
    return changed if changes and not changed.problem() else table
