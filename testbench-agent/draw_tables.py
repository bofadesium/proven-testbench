"""Draws the sample function tables, in the style of a datasheet. They are not copies of a manufacturer's page.

Text in square brackets gets a bar above it, which marks an active-low signal or an inverted value.
"""
import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONTS = Path("/usr/share/fonts/truetype")
CELL_HEIGHT, PADDING, MARGIN = 34, 14, 40


def font(size, style="Regular"):
    return ImageFont.truetype(str(FONTS / f"liberation/LiberationSans-{style}.ttf"), size)


def write(draw, center, text, face):
    """Writes text around a point, with a bar above each part in square brackets."""
    parts = [(piece, ImageFont.truetype(str(FONTS / "dejavu/DejaVuSans.ttf"), face.size) if piece == "⊕" else face,
              number % 2 == 1)
             for number, part in enumerate(re.split(r"[\[\]]", text)) for piece in re.split("(⊕)", part)]
    x, y = center[0] - sum(draw.textlength(part, font=used) for part, used, _ in parts) / 2, center[1]
    for part, used, barred in parts:
        width = draw.textlength(part, font=used)
        draw.text((x, y), part, font=used, fill="black", anchor="lm")
        if barred:
            top = y - face.size * 0.55
            draw.line((x, top, x + width - 1, top), fill="black", width=2)
        x += width


def draw_table(path, title, groups, rows, notes):
    """groups is a list of (heading, column names). Each row has one text for every column."""
    body, bold, small = font(19), font(19, "Bold"), font(15)
    names = [name for _, columns in groups for name in columns]
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    widths = [max(probe.textlength(re.sub(r"[\[\]]", "", text), font=bold) for text in column) + 2 * PADDING
              for column in zip(names, *rows)]
    column = 0
    for heading, columns in groups:  # a heading may need more room than its columns do
        part = slice(column, column + len(columns))
        missing = probe.textlength(heading, font=bold) + 2 * PADDING - sum(widths[part])
        widths[part] = [width + max(missing, 0) / len(columns) for width in widths[part]]
        column += len(columns)
    left = [MARGIN + sum(widths[:i]) for i in range(len(widths) + 1)]
    top = MARGIN + 44
    height = top + CELL_HEIGHT * (len(rows) + 2) + 24 * len(notes) + MARGIN
    width = max(left[-1] + MARGIN, 2 * MARGIN + max(probe.textlength(note, font=small) for note in notes))
    image = Image.new("RGB", (int(width), int(height)), "white")
    draw = ImageDraw.Draw(image)
    draw.text((MARGIN, MARGIN), title, font=font(22, "Bold"), fill="black")

    column = 0
    for heading, columns in groups:
        start, end = left[column], left[column + len(columns)]
        write(draw, ((start + end) / 2, top + CELL_HEIGHT / 2), heading, bold)
        column += len(columns)
        draw.line((end, top, end, top + CELL_HEIGHT * (len(rows) + 2)), fill="black", width=2)
    for i, name in enumerate(names):
        write(draw, ((left[i] + left[i + 1]) / 2, top + CELL_HEIGHT * 1.5), name, bold)
    for number, row in enumerate(rows):
        for i, text in enumerate(row):
            write(draw, ((left[i] + left[i + 1]) / 2, top + CELL_HEIGHT * (number + 2.5)), text, body)
    for line in range(len(rows) + 3):
        y = top + CELL_HEIGHT * line
        draw.line((left[0], y, left[-1], y), fill="black", width=2 if line in (0, 2, len(rows) + 2) else 1)
    draw.line((left[0], top, left[0], top + CELL_HEIGHT * (len(rows) + 2)), fill="black", width=2)
    for number, note in enumerate(notes):
        draw.text((MARGIN, top + CELL_HEIGHT * (len(rows) + 2) + 14 + 24 * number), note, font=small, fill="black")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)


LEVELS = "H = HIGH voltage level, L = LOW voltage level, X = don't care."


def cells(text):
    return text.split()


def decoder():
    rows = [cells("X H X X X X" + " H" * 8), cells("X X H X X X" + " H" * 8), cells("L X X X X X" + " H" * 8)]
    for number in range(8):
        select = ["H" if number >> bit & 1 else "L" for bit in (2, 1, 0)]
        rows.append(cells("H L L") + select + ["L" if output == number else "H" for output in range(8)])
    return ("3-line to 8-line decoder: function table",
            [("ENABLE", ["G1", "[G2A]", "[G2B]"]), ("SELECT", ["C", "B", "A"]),
             ("OUTPUTS", [f"Y{number}" for number in range(8)])],
            rows, [LEVELS, "A bar above a name marks an active-low signal. C is the most significant select bit."])


def comparator():
    equal = ["A3 = B3", "A2 = B2", "A1 = B1", "A0 = B0"]
    rows = []
    for bit in range(4):
        for sign, out in ((">", "H L L"), ("<", "L H L")):
            place = 3 - bit
            compare = equal[:bit] + [f"A{place} {sign} B{place}"] + ["X"] * (3 - bit)
            rows.append(compare + cells("X X X") + cells(out))
    for cascade, out in (("H L L", "H L L"), ("L H L", "L H L"), ("X X H", "L L H"), ("H H L", "L L L"), ("L L L", "H H L")):
        rows.append(equal + cells(cascade) + cells(out))
    return ("4-bit magnitude comparator: function table",
            [("COMPARING INPUTS", ["A3, B3", "A2, B2", "A1, B1", "A0, B0"]),
             ("CASCADING INPUTS", ["IGT", "ILT", "IEQ"]), ("OUTPUTS", ["QGT", "QLT", "QEQ"])],
            rows, [LEVELS, "A and B are 4-bit words. A3 and B3 are the most significant bits."])


def encoder():
    rows = [cells("H X X X X X X X X H H H H H"), cells("L H H H H H H H H H H H H L")]
    for number in range(7, -1, -1):
        inputs = ["X"] * number + ["L"] + ["H"] * (7 - number)
        code = ["L" if number >> bit & 1 else "H" for bit in (2, 1, 0)]
        rows.append(["L"] + inputs + code + ["L", "H"])
    return ("8-line to 3-line priority encoder: function table",
            [("INPUTS", ["[EI]"] + [f"[I{i}]" for i in range(8)]), ("OUTPUTS", ["[A2]", "[A1]", "[A0]", "[GS]", "[EO]"])],
            rows, [LEVELS, "A bar above a name marks an active-low signal."])


def alu():
    rows = [cells(select) + [function] for select, function in (
        ("L L L", "Clear"), ("H L L", "B minus A"), ("L H L", "A minus B"), ("H H L", "A plus B"),
        ("L L H", "A XOR B"), ("H L H", "A OR B"), ("L H H", "A AND B"), ("H H H", "Preset"))]
    return ("4-bit arithmetic logic unit: function table",
            [("SELECT", ["S0", "S1", "S2"]), ("OUTPUT", ["F"])], rows,
            ["H = HIGH voltage level, L = LOW voltage level.",
             "A, B and F are 4-bit words. Clear makes every bit of F LOW, and Preset makes every bit HIGH.",
             "Arithmetic is modulo 16 and uses the carry input CN, which is active HIGH:",
             "A plus B adds CN. A minus B and B minus A give the full difference when CN is HIGH,",
             "and one less than that when CN is LOW. CN has no effect on the other functions."])


def function_generator():
    table = """[A]            | A                | A plus 1
               [A + B]        | A + B            | (A + B) plus 1
               [A]B           | A + [B]          | (A + [B]) plus 1
               Logical 0      | minus 1          | zero
               [AB]           | A plus A[B]      | A plus A[B] plus 1
               [B]            | (A + B) plus A[B] | (A + B) plus A[B] plus 1
               A ⊕ B          | A minus B minus 1 | A minus B
               A[B]           | A[B] minus 1     | A[B]
               [A] + B        | A plus AB        | A plus AB plus 1
               [A ⊕ B]        | A plus B         | A plus B plus 1
               B              | (A + [B]) plus AB | (A + [B]) plus AB plus 1
               AB             | AB minus 1       | AB
               Logical 1      | A plus A         | A plus A plus 1
               A + [B]        | (A + B) plus A   | (A + B) plus A plus 1
               A + B          | (A + [B]) plus A | (A + [B]) plus A plus 1
               A              | A minus 1        | A"""
    rows = [["H" if code >> bit & 1 else "L" for bit in (3, 2, 1, 0)] + [cell.strip() for cell in line.split("|")]
            for code, line in enumerate(table.splitlines())]
    return ("4-bit arithmetic logic unit: function table for active-high data",
            [("SELECT", ["S3", "S2", "S1", "S0"]), ("M = H: LOGIC", ["F"]),
             ("M = L: ARITHMETIC", ["[CN] = H (no carry)", "[CN] = L (with carry)"])], rows,
            ["H = HIGH voltage level, L = LOW voltage level.",
             "A, B and F are 4-bit words. In this table + means OR, AB means A AND B, and a bar inverts what is under it.",
             "\"plus\" and \"minus\" are arithmetic, in 4-bit two's complement. The carry input has no effect when M = H."])


def segments():
    shapes = """1111110 0110000 1101101 1111001 0110011 1011011 0011111 1110000 1111111 1110011
                0001101 0011001 0100011 1001011 0001111 0000000""".split()
    rows = [[str(value)] + ["H", "H"] + ["H" if value >> bit & 1 else "L" for bit in (3, 2, 1, 0)]
            + ["ON" if lit == "1" else "OFF" for lit in shape] for value, shape in enumerate(shapes)]
    rows.append(cells("BI L X X X X X") + ["OFF"] * 7)
    rows.append(cells("LT H L X X X X") + ["ON"] * 7)
    return ("BCD to seven-segment decoder: function table",
            [("DECIMAL OR FUNCTION", [""]), ("INPUTS", ["[BI]", "[LT]", "D", "C", "B", "A"]),
             ("SEGMENTS", list("abcdefg"))], rows,
            [LEVELS, "D is the most significant bit. ON means that the output is LOW, since the outputs are active low.",
             "BI = L turns every segment off, whatever the other inputs are."])


def calculator():
    rows = [[code, *texts] for code, *texts in (
        ("000", "Add", "A + B", "1 if out of range"), ("001", "Subtract", "A − B", "1 if out of range"),
        ("010", "Not used", "0", "0"), ("011", "Not used", "0", "0"), ("100", "Equal", "A = B", "0"),
        ("101", "Greater than", "A > B", "0"), ("110", "Less than", "A < B", "0"), ("111", "Is zero", "A = 0", "0"))]
    return ("6-bit calculator ALU: operation table",
            [("INPUT", ["operation"]), ("FUNCTION", [""]), ("OUTPUTS", ["result", "overflow"])], rows,
            ["A, B and result are 6-bit words. Add and subtract take them as two's complement numbers, from −32 to 31.",
             "overflow is 1 when the true sum or difference is out of that range. result then has its lowest 6 bits.",
             "A comparison makes result 1 if it is true and 0 if it is false. It takes A and B as unsigned numbers."])


def drawn_from(name, title, groups, notes):
    """A table with the rows of an approved contract, where ~(D0) is D0 with a bar above it."""
    rows = json.loads((HERE / f"designs/{name}/contract.json").read_text())["rows"]
    texts = [[cell if isinstance(cell, str) else next(iter(cell)) for cell in row] for row in rows]
    return title, groups, [[re.sub(r"~\((\w+)\)", r"[\1]", text) for text in row] for row in texts], notes


def selector():
    return drawn_from("mux151", "8-line to 1-line data selector: function table",
                      [("STROBE", ["[G]"]), ("SELECT", ["C", "B", "A"]), ("OUTPUTS", ["Y", "W"])],
                      [LEVELS, "D0 to D7 are the levels of the data inputs. A bar above a level inverts it.",
                       "C is the most significant select bit."])


def decimal():
    return drawn_from("dec42", "BCD to decimal decoder: function table",
                      [("BCD INPUT", list("DCBA")), ("DECIMAL OUTPUT", [str(number) for number in range(10)])],
                      ["H = HIGH voltage level, L = LOW voltage level. D is the most significant bit."])


def shifter():
    return drawn_from("shift8", "8-bit shifter: operation table",
                      [("INPUT", ["OP"]), ("OUTPUTS", ["Y7 to Y0", "COUT"])],
                      ["A7 to A0 are the bits of the input word, and CIN is the carry input.",
                       "The bits of Y are listed from Y7 on the left to Y0 on the right."])


def saturating():
    return drawn_from("sat5", "5-bit saturating adder and subtractor: function table",
                      [("INPUTS", ["SGN", "SUB", "TRUE RESULT"]), ("OUTPUTS", ["Y", "SAT"])],
                      ["TRUE RESULT is A + B when SUB = 0 and A − B when SUB = 1, before it is cut to 5 bits.",
                       "With SGN = 1, A, B and Y are two's complement numbers from −16 to 15.",
                       "With SGN = 0, they are unsigned numbers from 0 to 31."])


def branches():
    return drawn_from("branch", "Branch unit: function table", [("INPUT", ["FUNCT3"]), ("OUTPUT", ["TAKEN"])],
                      ["TAKEN is 1 if the condition holds, and otherwise 0. RS1 and RS2 are words of 5 bits.",
                       "A signed comparison takes them as two's complement numbers."])


def control():
    return drawn_from("aludec", "ALU decoder: function table",
                      [("INPUTS", ["ALUOP", "FUNCT"]), ("OUTPUTS", ["ALUCTL", "ILLEGAL"])],
                      ["All values are binary. X = don't care. \"any other\" is every FUNCT that has no row of its own."])


def byte_lanes():
    return drawn_from("lanes", "Byte lanes of a 32-bit store: function table",
                      [("INPUTS", ["WE", "SZ1", "SZ0", "AD1", "AD0"]), ("BYTE ENABLES", ["BE3", "BE2", "BE1", "BE0"]), ("", ["FAULT"])],
                      [LEVELS, "SZ1 and SZ0 are the size of the store, and AD1 and AD0 the lowest bits of its address."])


def rounding():
    return drawn_from("round", "Rounding decision: function table",
                      [("INPUTS", ["RM", "SIGN", "L", "G", "S"]), ("OUTPUTS", ["UP", "BAD"])],
                      ["All values are binary. X = don't care. SIGN is 1 for a negative result.",
                       "L is the lowest bit that is kept, G the first bit that is dropped, and S is 1 if any later bit is 1."])


def parity():
    return drawn_from("par280", "9-bit parity generator and checker: function table",
                      [("INPUTS", ["NUMBER OF INPUTS I0 TO I8 THAT ARE HIGH"]), ("OUTPUTS", ["EVEN", "ODD"])],
                      ["H = HIGH voltage level, L = LOW voltage level."])


TABLES = {"lab9ALU": calculator, "dec138": decoder, "cmp85": comparator, "enc148": encoder, "alu381": alu, "seg47": segments,
          "alu181": function_generator, "mux151": selector, "dec42": decimal, "shift8": shifter, "sat5": saturating,
          "branch": branches, "aludec": control, "lanes": byte_lanes, "round": rounding, "par280": parity}  # what draw_table needs besides the path

if __name__ == "__main__":
    for name, table in TABLES.items():
        draw_table(HERE / f"designs/{name}/table.png", *table())
