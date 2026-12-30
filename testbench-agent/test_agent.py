"""Checks the agent's own logic, without calling a model: python3 -m unittest"""
import json
import random
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import antt
import cell_check
import draw_tables
import invariant
import read_table
import row_check
import write_model
from openai import OpenAIError
from PIL import Image, ImageDraw

from agent import describe, load_contract, renamed
from bugs import Bug, versions_of
from clocked import ClockedContract
from compare import score
from compare_reading import approved, exchanged
from draw_tables import TABLES
from facts import State, false_in
from netlist import Circuit, NetlistError, as_built
from row_check import Line, check_rows, lines_of, plain
from rules import Contract, Port, RuleError, evaluate, parse, read_ports
from sequences import Tester, history, table
from simulate import responses, set_at_once, simulate, verilator
from table import Doubt, Table, merge

DESIGNS = Path(__file__).resolve().parent / "designs"
MODULE = """module gate (
    input  logic       en_n,  // enable, active low
    input  logic [1:0] sel,
    output logic [3:0] y
);
    always_comb begin
        y = 4'b1111;
        if (!en_n) y[sel] = 1'b0;
    end
endmodule
"""
GATE = read_ports(MODULE)
TABLE = {
    "columns": [{"heading": "EN", "signal": "en_n"}, {"heading": "S1", "signal": "sel[1]"},
                {"heading": "S0", "signal": "sel[0]"}] + [{"heading": f"Y{n}", "signal": f"y[{n}]"} for n in range(4)],
    "rows": [["H", "X", "X", "H", "H", "H", "H"], ["L", "L", "L", "L", "H", "H", "H"],
             ["L", "L", "H", "H", "L", "H", "H"], ["L", "H", "L", "H", "H", "L", "H"],
             ["L", "H", "H", "H", "H", "H", "L"]],
    "meanings": {"H": "1", "L": "0", "X": "x"},
}
KEY = [0b1110, 0b1101, 0b1011, 0b0111] + [0b1111] * 4
OPERANDS = ["a", "b", "c", "a[2]", "b[3:1]", "4'd9", "2'b10", "7", "1'b1", "3'sb101", "{a, c}", "{b[0], a[3:2]}",
            "$signed(a)", "$signed(b)", "$signed({c, a})", "$signed(c)"]
SIGNS = ["+", "-", "&", "|", "^", "==", "!=", "<", "<=", ">", ">=", "&&", "||", "~", "!", "<<", ">>"]
needs_verilator = unittest.skipUnless(shutil.which(verilator()[0]), "Verilator is not installed")
needs_antt = unittest.skipUnless((antt.home() / "antt").is_file(), "AnTT is not installed")


def changed(row: int, column: int, text: str) -> dict:
    """The table with one cell read differently."""
    data = json.loads(json.dumps(TABLE))
    data["rows"][row][column] = text
    return data


def add_rules(*rules: tuple[str, str]) -> Contract:
    return Contract("add", [Port("a", 4), Port("b", 4), Port("c", 1)], [Port("y", 4)],
                    [{"when": when, "then": {"y": value}} for when, value in rules])


def expression(choose: random.Random, depth: int) -> str:
    """A random expression over the 4-bit words a and b and the bit c."""
    if depth == 0 or choose.random() < 0.2:
        return choose.choice(OPERANDS)
    sign = choose.choice(SIGNS)
    if sign in "~!":
        return f"{sign}({expression(choose, depth - 1)})"
    if sign in ("<<", ">>"):
        return f"({expression(choose, depth - 1)} {sign} {choose.choice('123')})"
    return f"({expression(choose, depth - 1)} {sign} {expression(choose, depth - 1)})"


def queue(change=lambda source: source) -> tuple[ClockedContract, str]:
    """The queue of eight bytes with its contract, and its source after a change."""
    source = (DESIGNS / "fifo8/fifo8.sv").read_text()
    return load_contract(DESIGNS / "fifo8/contract.json", source), change(source)


class Scripted:
    """Stands in for Nemotron, and records what it was sent."""

    def __init__(self, *answers: str):
        self.answers, self.sent, self.spent = list(answers), [], 0.0

    def ask(self, messages, effort="medium"):
        self.sent.append(list(messages))
        return SimpleNamespace(text=self.answers.pop(0), cost=0.5, finished=True)


def lines(*texts: str) -> list[Line]:
    """Lines of a picture, each read once so far."""
    return [Line(None, [text]) for text in texts]


class Rules(unittest.TestCase):
    def test_finds_uncovered_inputs(self):
        self.assertIn("no rule covers", add_rules(("a > b", "a")).problem())

    def test_finds_rules_that_disagree(self):
        self.assertIn("disagree", add_rules(("a >= b", "a"), ("a <= b", "c")).problem())
        self.assertIsNone(add_rules(("a >= b", "a"), ("a <= b", "b")).problem())

    def test_refuses_what_it_cannot_read(self):
        for rule in (("1", "a ? b : c"), ("1", "a + d"), ("1", "a[4]"), ("1", "$clog2(a)")):
            with self.assertRaises(RuleError):
                add_rules(rule)

    def test_refuses_numbers_that_do_not_exist(self):
        for number in ("4'b12", "4'd1A", "0'd1"):
            with self.assertRaises(RuleError):
                add_rules(("1", number))

    def test_refuses_too_many_inputs(self):
        with self.assertRaisesRegex(RuleError, "64 input bits"):
            Contract("wide", [Port("a", 32), Port("b", 32)], [Port("y", 1)], [{"when": "1", "then": {"y": "a == b"}}])

    def test_refuses_an_inverted_carry(self):
        with self.assertRaises(RuleError):
            add_rules(("1", "b - a - ~c"))
        add_rules(("1", "(a | ~b) + 1"))  # the high bits that ~ sets here are cut off anyway

    def test_refuses_comparisons_that_wrap_around(self):
        for when in ("a + b > 4'd9", "a - b > 3", "$signed(a) > b", "$signed(a) - $signed(b) > 4'sd3"):
            with self.assertRaises(RuleError):
                add_rules((when, "a"))
        for when in ("a + b > 9", "a > b + 3", "$signed(a) - $signed(b) < -8", "$signed(a) > 4'sd3"):
            add_rules((when, "a"))

    @needs_verilator
    def test_agrees_with_systemverilog(self):
        """Random expressions have the same value here as in Verilator."""
        inputs, choose = [Port("a", 4), Port("b", 4), Port("c", 1)], random.Random(1)
        ports = {port.name: port for port in inputs}

        texts = [expression(choose, 3) for _ in range(150)]
        outputs = [Port(f"y{number}", 5) for number in range(len(texts))]
        source = ("module mix (input logic [3:0] a, input logic [3:0] b, input logic c, "
                  + ", ".join(f"output logic [4:0] {port.name}" for port in outputs) + ");\n"
                  + "".join(f"assign {port.name} = {text};\n" for port, text in zip(outputs, texts)) + "endmodule\n")
        got = responses("mix", inputs, outputs, [source])[0]
        for index, word in enumerate(got):
            values = {"a": index >> 5, "b": index >> 1 & 15, "c": index & 1}
            wanted = "".join(f"{evaluate(parse(text, ports), values, ports, 5) % 32:05b}" for text in texts)
            self.assertEqual(word, wanted)


class Ports(unittest.TestCase):
    def test_reads_lists_and_comments(self):
        name, inputs, outputs = read_ports("""module old(
            input logic [5:0] A, B, // two values, both signed
            input logic [2:0] operation, /* what to do */ input clk,
            output logic overflow, // 1 = overflow
            output reg [5:0] result
        ); endmodule""")
        self.assertEqual(name, "old")
        self.assertEqual(inputs, [Port("A", 6), Port("B", 6), Port("operation", 3), Port("clk", 1)])
        self.assertEqual(outputs, [Port("overflow", 1), Port("result", 6)])

    def test_refuses_what_it_cannot_read(self):
        for ports in ("a, b", "input logic [N-1:0] a", "input logic [3:0] a [2]"):
            with self.assertRaises(RuleError):
                read_ports(f"module m({ports}); endmodule")
        with self.assertRaisesRegex(RuleError, "parameters"):
            read_ports("module m #(parameter N = 4) (input logic [3:0] a); endmodule")


COMMENTED = """/* The module gate (input a);
   is described below. */
// This module replaces an older one.
module chip (
    input  logic a,  // the input (active low);
    output logic y
);
    assign y = !a;
endmodule : chip
"""


class Comments(unittest.TestCase):
    def test_ports_and_header(self):
        self.assertEqual(read_ports(COMMENTED), ("chip", [Port("a", 1)], [Port("y", 1)]))
        header = read_table.header_of(COMMENTED)
        self.assertTrue(header.startswith("module chip (") and header.endswith("output logic y\n);"), header)

    def test_another_version_gets_the_name(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chip.sv"
            path.write_text(COMMENTED)
            self.assertEqual(renamed(path, "gate"), COMMENTED.replace("module chip", "module gate").replace(": chip", ": gate"))
            self.assertEqual(renamed(path, "chip"), COMMENTED)


class Tables(unittest.TestCase):
    def test_becomes_rules(self):
        contract = Table.from_json(*GATE, TABLE).contract()
        self.assertIsNone(contract.problem())
        self.assertEqual(contract.expected(), KEY)
        self.assertEqual(contract.rules[1].text, "when en_n == 0 && sel == 2'b00: y = 4'b1110")

    def test_a_condition_with_or_stays_together(self):
        """A row with "a < 1 or a > 2" and B = H applies only if b is high."""
        a, b, y = Port("a", 2), Port("b", 1), Port("y", 1)
        table = Table.from_json("either", [a, b], [y], {
            "columns": [{"heading": "A", "signal": None}, {"heading": "B", "signal": "b"}, {"heading": "Y", "signal": "y"}],
            "rows": [["outer", "L", "L"], ["outer", "H", "H"], ["inner", "X", "H"]],
            "meanings": {"outer": "a < 1 || a > 2", "inner": "a > 0 && a < 3", "L": "0", "H": "1", "X": "x"}})
        self.assertIsNone(table.contract().problem())
        self.assertEqual(table.contract().expected(), [0, 1, 1, 1, 1, 1, 0, 1])

    def test_a_mode_can_choose_between_columns(self):
        data = {"columns": [{"heading": "S", "signal": "sel"},
                            {"heading": "EN = H", "signal": "y", "when": "en_n == 1"},
                            {"heading": "EN = L", "signal": "y", "when": "en_n == 0"}],
                "rows": [["any", "off", "S"]], "meanings": {"any": "x", "off": "4'd15", "S": "{2'b00, sel}"}}
        self.assertEqual(Table.from_json(*GATE, data).contract().expected(), [0, 1, 2, 3] + [15] * 4)

    def test_refuses_incomplete_tables(self):
        short = json.loads(json.dumps(TABLE))
        short["columns"].pop()
        for data in (short, changed(1, 0, "Z"), changed(1, 3, "X"), {"rows": []}):
            with self.assertRaises(RuleError):
                Table.from_json(*GATE, data).contract()

    def test_most_common_reading_wins(self):
        tables = [Table.from_json(*GATE, data) for data in (changed(2, 4, "H"), TABLE, TABLE)]
        table, doubts, copies = merge(tables)
        self.assertEqual(table.contract().expected(), KEY)
        self.assertEqual([(doubt.row, doubt.column, doubt.votes) for doubt in doubts],
                         [(2, 4, (("L", "0", 2), ("H", "1", 1)))])
        self.assertEqual(copies, 3)
        self.assertIn("**L** ?", table.markdown(doubts))

    def test_a_text_can_mean_something_else_in_another_row(self):
        data = changed(4, 6, {"H": "0"})
        table = Table.from_json(*GATE, data)
        self.assertEqual(table.contract().expected(), KEY)
        self.assertEqual(Table.from_json(*GATE, table.to_json()).contract().expected(), KEY)
        self.assertIn("- H is `1` in row 1, 2, 3, 4, 5, and `0` in row 5 (Y3)", table.markdown())

    def test_accepts_other_ways_to_say_the_same(self):
        """Digits need no meaning, ports may be in the wrong case, and a column that only has names is left out."""
        data = {"columns": [{"heading": "S", "signal": "SEL"}, {"heading": "FUNCTION", "signal": None},
                            {"heading": "Y", "signal": "Y"}],
                "rows": [["00", "Clear", "S"], ["01", "Clear", "S"], ["10", "Set", "1010"], ["11", "Set", "1010"]],
                "meanings": {"S": "{EN_N, 1'b0, Sel}", "10": "10"}}
        self.assertEqual(Table.from_json(*GATE, data).contract().expected(), [0, 1, 10, 10, 8, 9, 10, 10])

    def test_other_spellings_are_no_doubt(self):
        other = json.loads(json.dumps(TABLE).replace('"H"', '"1"').replace('"L"', '"LOW"'))
        self.assertEqual(merge([Table.from_json(*GATE, TABLE), Table.from_json(*GATE, other)])[1], [])


class Rows(unittest.TestCase):
    PAGE = ("EN|S1 S0|Y0 Y1 Y2 Y3", "H|X X|H H H H", "L|L L|L H H H", "L|L H|H L H H", "L|H L|H H L H", "L|H H|H H H L", "L = LOW")

    def check(self, table: dict, page: tuple[str, ...], again: str = ""):
        """Compares a table with a page of which some lines have to be read again."""
        model = Scripted(*[again] * 20)
        with mock.patch.object(row_check, "picture", return_value={}):
            result = check_rows(model, Table.from_json(*GATE, table), [], 5, lines(*page))
        self.prompts = [messages[0]["content"][1]["text"] for messages in model.sent]
        return *result, len(model.sent)

    def test_cuts_a_picture_into_its_lines(self):
        for name, table in TABLES.items():
            _, _, rows, notes = table()
            with Image.open(DESIGNS / name / "table.png") as image:
                self.assertEqual(len(lines_of(image)), 1 + 2 + len(rows) + len(notes), name)
        self.assertEqual(lines_of(Image.new("RGB", (300, 200), "white")), [])

    def test_reads_a_row_only_once_if_it_agrees(self):
        table, doubts, unread, asked = self.check(TABLE, self.PAGE)
        self.assertEqual((table.contract().expected(), doubts, unread, asked), (KEY, [], {}, 0))

    def test_a_row_counts_more_than_the_copies(self):
        table, doubts, unread, asked = self.check(changed(2, 4, "H"), self.PAGE, again=self.PAGE[3])
        self.assertEqual((table.contract().expected(), unread, asked), (KEY, {}, 2))
        self.assertEqual([(doubt.row, doubt.column, doubt.votes, doubt.alone) for doubt in doubts], [(2, 4, (("H", "1", 5),), "L")])

    def test_one_slip_in_a_row_changes_nothing(self):
        page = (*self.PAGE[:3], "L|L H|H H H H", *self.PAGE[4:])
        table, doubts, unread, asked = self.check(TABLE, page, again=self.PAGE[3])
        self.assertEqual((table.contract().expected(), doubts, unread, asked), (KEY, [], {}, 2))

    def test_says_how_many_cells_there_are_when_it_asks_again(self):
        """It can miscount a long run of the same letter."""
        page, again = (*self.PAGE[:2], "L|L L|L H H H H", *self.PAGE[3:]), self.PAGE[2]
        self.assertEqual(self.check(TABLE, page, again)[1:], ([], {}, 2))
        self.assertTrue(all(prompt.endswith("There are 7 cells.") for prompt in self.prompts))
        self.assertEqual(self.check(TABLE, tuple(f"name|{line}" for line in page), f"name|{again}")[1:], ([], {}, 2))
        self.assertTrue(all(prompt.endswith("There are 8 cells.") for prompt in self.prompts))

    def test_names_the_rows_that_it_cannot_compare(self):
        page = (*self.PAGE[:3], "L|L H|H L H", *self.PAGE[4:])  # without one of its cells
        table, doubts, unread, asked = self.check(TABLE, page, again="L|L H|H L H")
        self.assertEqual((table.contract().expected(), doubts, unread, asked), (KEY, [], {3 - 1: "L|L H|H L H"}, 4))
        self.assertEqual(self.check(TABLE, ())[2], dict.fromkeys(range(5), ""))

    def test_knows_a_column_of_names(self):
        names = ("", "Off", "None", "One", "Two", "Three", "")
        for page in ([f"{name}|{line}" for name, line in zip(names, self.PAGE)],
                     [line.replace("|", f"|{name}|", 1) for name, line in zip(names, self.PAGE)]):
            self.assertEqual(self.check(TABLE, tuple(page))[1:], ([], {}, 0))

    def test_keeps_the_copy_if_the_rows_contradict_each_other(self):
        page = (*self.PAGE[:2], "H|L L|L H H H", *self.PAGE[3:])  # with the enable of row 1
        table, doubts, _, _ = self.check(TABLE, page, again=page[2])
        self.assertEqual(table.contract().expected(), KEY)
        self.assertEqual([(doubt.row, doubt.column, doubt.alone) for doubt in doubts], [(1, 0, "H")])

    def test_an_error_of_the_server_counts_as_no_answer(self):
        model = SimpleNamespace(ask=mock.Mock(side_effect=OpenAIError("too many requests")))
        with mock.patch.object(row_check, "picture", return_value={}):
            self.assertEqual(row_check.check_rows(model, Table.from_json(*GATE, TABLE), [], 5, lines(*self.PAGE[1:3]))[2],
                             dict.fromkeys(range(2, 5), ""))

    def test_ignores_how_a_text_is_written(self):
        for same in (("~A B", "A\u0305B", "~(A)B"), ("~(A B)", "~(AB)"), ("A - B", "A \u2212 B", "a \u2013 b"), ("A \u2295 B", "A ^ B"),
                     ("A == B", "A = B"), ("A >= B", "A \u2265 B")):
            self.assertEqual(len(set(map(plain, same))), 1, same)
        self.assertNotEqual(plain("~(A B)"), plain("~A B"))

    def test_the_drawings_show_the_approved_contracts(self):
        """Also after some rows have exchanged their outputs."""
        def shown(drawing: tuple) -> list[list[str]]:
            _, groups, rows, _ = drawing
            headings = [heading for _, columns in groups for heading in columns]  # a column of names has none
            return [[plain(re.sub(r"\[(.*?)\]", r"~(\1)", text)) for heading, text in zip(headings, row) if heading] for row in rows]

        def meant(contract: dict) -> list[list[str]]:
            return [[plain(cell if isinstance(cell, str) else next(iter(cell))) for cell in row] for row in contract["rows"]]

        for name, table in TABLES.items():
            self.assertEqual(shown(table()), meant(approved(name)[1]))
        for name in ("dec138", "lab9ALU", "seg47"):
            drawing, contract = exchanged(name, 1)
            self.assertEqual(shown(drawing), meant(contract))
            self.assertEqual(sum(one != other for one, other in zip(meant(contract), meant(approved(name)[1]))), 4)


class Cells(unittest.TestCase):
    """A gate array with formulas, in a picture that is drawn for the test. In its notes, + means OR."""
    PORTS = ("gates", [Port("s", 2), Port("a", 4), Port("b", 4)], [Port("f", 4)])
    DRAWN = [["L", "L", "A[B]"], ["L", "H", "[A]B"], ["H", "L", "[AB]"], ["H", "H", "A + B"]]
    TEXTS = ["A ~B", "~A B", "~(A B)", "A + B"]
    MEANT = {"A ~B": "a & ~b", "~A B": "~a & b", "~(A B)": "~(a & b)", "A + B": "a | b"}

    def table(self, texts: list[str], **meanings: str) -> Table:
        return Table.from_json(*self.PORTS, {
            "columns": [{"heading": "S1", "signal": "s[1]"}, {"heading": "S0", "signal": "s[0]"}, {"heading": "F", "signal": "f"}],
            "rows": [[*row[:2], text] for row, text in zip(self.DRAWN, texts)],
            "meanings": {"L": "0", "H": "1", **self.MEANT, "A + B": meanings.get("plus", "a | b")}})

    def check(self, table: Table, read: list[str], asked: dict | list | None = None, doubts: list[Doubt] = ()):
        """Checks a table with cells that are read as given, by the row that they are in. A list has an answer for each time."""
        answers = iter(asked if isinstance(asked, list) else [asked] * cell_check.ASKED)
        lines = [Line(Image.new("RGB", (1, 1)), ["|".join(plain(cell.text) for cell in row)] * 2) for row in table.rows]
        pictures = {id(line.image): row for line, row in zip(lines, range(4))}
        self.sent = []

        def ask(messages, effort="medium"):
            shown, text = messages[0]["content"]
            self.sent.append(text["text"])
            return SimpleNamespace(text=json.dumps(next(answers)) if effort == "medium" else read[shown])

        def cells(image):
            row = pictures[id(image)]
            return [(None, True), (None, True), (row, False)]

        with mock.patch.object(cell_check, "picture", side_effect=lambda image, width=0: image), \
                mock.patch.object(cell_check, "cells_of", side_effect=cells):
            return cell_check.check_cells(SimpleNamespace(ask=ask), "module", Path("table.png"), table, list(doubts), 5, {}, lines)

    def test_cuts_the_drawings_into_cells(self):
        for name, table in TABLES.items():
            _, groups, rows, _ = table()
            with Image.open(DESIGNS / name / "table.png") as image:
                lines = lines_of(image.convert("RGB"))[3:3 + len(rows)]
            for row, line in zip(rows, lines):
                self.assertEqual([single for _, single in cell_check.cells_of(line)], [len(text) == 1 for text in row], (name, row))
        self.assertEqual(cell_check.cells_of(Image.new("RGB", (300, 60), "white")), [])

    def test_moves_a_letter_with_a_bar_away_from_its_neighbours(self):
        """Then Nemotron can see where the bar ends."""
        def widths(text: str) -> tuple[list[int], int]:
            image = Image.new("RGB", (200, 60), "white")
            draw_tables.write(ImageDraw.Draw(image), (100, 30), text, draw_tables.font(19))
            (cell, _), = cell_check.cells_of(image)
            return [piece.right - piece.left for piece in cell_check.strokes(cell)], cell.width

        self.assertGreater(widths("A[B]")[1], widths("AB")[1] + cell_check.LETTER / 2)
        self.assertEqual(len(widths("A[B]")[0]), 3)  # A, B and the bar, without a rest of the bar above the A
        self.assertEqual(widths("[AB]")[0][0], max(widths("[AB]")[0]))  # one bar above both

    def test_a_cell_is_read_once_if_it_agrees(self):
        table, doubts, _ = self.check(self.table(self.TEXTS), self.TEXTS)
        self.assertEqual((table.to_json(), doubts, len(self.sent)), (self.table(self.TEXTS).to_json(), [], 4))

    def test_a_cell_counts_more_than_the_copies(self):
        copied = self.table(["~(A B)", *self.TEXTS[1:]])
        table, (doubt,), _ = self.check(copied, self.TEXTS, self.MEANT)
        self.assertEqual(table.contract().expected(), self.table(self.TEXTS).contract().expected())
        self.assertEqual((doubt.row, doubt.column, doubt.alone), (0, 2, "A ~B"))
        self.assertEqual(len(self.sent), 4 + 2 + cell_check.ASKED)

    def test_a_cell_in_doubt_is_read_three_times(self):
        """One reading can have the same mistake as the copies."""
        doubt = Doubt(0, 2, (("A ~B", "a & ~b", 3), ("~(A B)", "~(a & b)", 2)))
        self.check(self.table(self.TEXTS), self.TEXTS, self.MEANT, [doubt])
        self.assertEqual(len(self.sent), 4 + 2 + cell_check.ASKED)

    def test_the_meaning_counts_on_which_the_answers_agree(self):
        copied = self.table(["~(A B)", *self.TEXTS[1:]], plus="a + b")  # every copy took + for plus
        table, doubts, _ = self.check(copied, self.TEXTS, self.MEANT)
        self.assertEqual(table.rows[3][2].meaning, "a | b")
        self.assertEqual([(doubt.row, doubt.asked) for doubt in doubts], [(0, (("a & ~b", 5),)), (3, (("a | b", 5),))])

    def test_three_answers_are_enough_if_most_copies_say_the_same(self):
        plus = {**self.MEANT, "A + B": "a + b"}
        for copied, changed, sure in (("a | b", "a | b", True), ("a + b", "a + b", False)):
            doubt = Doubt(3, 2, (("A + B", copied, 3), ("A + B", "a + b" if copied == "a | b" else "a | b", 2)))
            table, (doubt,), _ = self.check(self.table(self.TEXTS, plus=copied), self.TEXTS, [self.MEANT, plus] * 2 + [self.MEANT], [doubt])
            self.assertEqual((table.rows[3][2].meaning, doubt.sure), (changed, sure))  # if it isn't sure, examples decide

    def test_answers_that_cannot_be_used_change_nothing(self):
        for asked in (None, {}, {"A + B": "a plus b"}):
            table, doubts, _ = self.check(self.table(["~(A B)", *self.TEXTS[1:]]), self.TEXTS, asked)
            self.assertEqual(table.rows[3][2].meaning, "a | b")
            self.assertEqual([(doubt.row, doubt.alone) for doubt in doubts], [(0, "A ~B")])


class Approval(unittest.TestCase):
    def test_says_what_to_check(self):
        doubts = [Doubt(1, 4, (("L", "0", 4), ("H", "1", 1)), alone="H"), Doubt(2, 3, (("H", "1", 3), ("H", "0", 2)), alone="H", fits="1"),
                  Doubt(2, 5, (("H", "1", 5),), asked=(("0", 4), ("x", 1)))]
        text = describe(read_table.Reading(Table.from_json(*GATE, TABLE), doubts, 5, {3: "L|H L|H H L", 4: ""}), 5)
        for part in ("5 of 5 copies", "3 of 5 rows were also read by themselves", "**H** ?", "\n| 3 | ", "\n| **4** ? | ",
                     "row 2, Y1: the copies have 'L' (`0`) 4 times, 'H' (`1`) once. By itself, it was read as 'H'.\n",
                     "row 3, Y0: the copies have 'H' (`1`) 3 times, 'H' (`0`) 2 times. Worked examples fit `1`.\n",
                     "Y2: the copies have 'H' (`1`) 5 times. Asked only for the meaning, Nemotron said `0` 4 times, `x` once.\n",
                     "row 4: by itself, it was read as 'L|H L|H H L'.\n", "row 5: it couldn't be read by itself."):
            self.assertIn(part, text)


class Examples(unittest.TestCase):
    """An ALU whose table is clear, but the copies understand its subtraction in different ways."""
    PORTS = ("alu", [Port("a", 4), Port("b", 4), Port("c", 1)], [Port("y", 4)])

    def settle(self, meanings: list[str], truth) -> tuple[str, str | None]:
        """What the table means after Nemotron has worked out examples, if its answers follow the truth."""
        data = {"columns": [{"heading": "C", "signal": "c"}, {"heading": "Y", "signal": "y"}],
                "rows": [["L", "A minus B"], ["H", "A"]], "meanings": {"L": "0", "H": "1", "A": "a", "A minus B": meanings[0]}}
        doubt = Doubt(0, 1, tuple(("A minus B", meaning, 5 - n) for n, meaning in enumerate(meanings)), alone="A minus B")

        def ask(messages):
            values = {name: int(value) for name, value in re.findall(r"\b([abc]) = (\d+)", messages[0]["content"][1]["text"])}
            self.assertEqual(values["c"], 0)  # the row doesn't apply to other inputs
            return SimpleNamespace(text=str(truth(**values)))

        with mock.patch.object(read_table, "picture", return_value={}), mock.patch.object(
                Path, "read_text", return_value="module alu(input [3:0] a, b, input c, output [3:0] y);"):
            table, (doubt,) = read_table.work_out(SimpleNamespace(ask=ask), Path("alu.sv"), Path("table.png"),
                                                  Table.from_json(*self.PORTS, data), [doubt])
        return table.rows[0][1].meaning, doubt.fits

    def test_the_meaning_that_fits_them_counts(self):
        meanings = ["a - b + 1", "a - b", "b - a"]
        for meaning, truth in zip(meanings, (lambda a, b, c: (a - b + 1) % 16, lambda a, b, c: (a - b) % 16, lambda a, b, c: (b - a) % 16)):
            self.assertEqual(self.settle(meanings, truth), (meaning, meaning))

    def test_the_vote_stays_if_none_fits(self):
        self.assertEqual(self.settle(["a - b + 1", "a - b"], lambda a, b, c: "I can't say"), ("a - b + 1", None))
        self.assertEqual(self.settle(["a + b", "b + a"], lambda a, b, c: (a + b) % 16), ("a + b", None))  # nothing tells them apart


class Reading(unittest.TestCase):
    def read(self, *answers):
        model = Scripted(*answers)
        with mock.patch.object(Path, "read_text", return_value=MODULE), \
                mock.patch.object(read_table, "picture", return_value={}):
            return read_table.read_once(model, Path("gate.sv"), Path("table.png")), model

    def test_sends_a_problem_back(self):
        table, model = self.read("no table", "```json\n" + json.dumps(TABLE) + "\n```")
        self.assertEqual(table.contract().expected(), KEY)
        self.assertIn("not JSON", model.sent[1][-1]["content"])

    def test_asks_only_for_missing_meanings(self):
        data = dict(TABLE, meanings={"H": "1", "L": "0"})
        table, model = self.read(json.dumps(data), '{"X": "x"}')
        self.assertEqual(table.contract().expected(), KEY)
        self.assertIn('["X"]', model.sent[1][-1]["content"])

    def test_the_model_never_sees_the_circuit(self):
        _, model = self.read(json.dumps(TABLE))
        prompt = model.sent[0][0]["content"][1]["text"]
        self.assertIn("active low", prompt)
        self.assertNotIn("always_comb", prompt)


class Models(unittest.TestCase):
    GOOD = "```antt\nfrom std.Bool use cond\nmodel : ℕ → ℕ → Bool → ℕ\nmodel a b c = max a b\n```"
    CONTRACT = add_rules(("a > b", "a"), ("a <= b", "b"))

    def attempts(self, model, *verdicts):
        """Each model is tried with every tactic until one of them proves it, so a refusal takes two verdicts."""
        with mock.patch.object(antt, "prove", side_effect=[antt.Verdict(*verdict) for verdict in verdicts]) as prove:
            return write_model.write_model(model, self.CONTRACT, len(model.answers)), prove

    def test_needs_a_model(self):
        for answer in ("max a b", "```antt\nhelper : ℕ\nhelper = 1\n```"):
            with self.assertRaises(write_model.Rejected):
                write_model.definitions(answer)
        self.assertEqual(write_model.definitions(self.GOOD), "model : ℕ → ℕ → Bool → ℕ\nmodel a b c = max a b")

    def test_a_refusal_goes_back_to_the_model(self):
        refused = (False, "src/Model.antt:3:5: the goal fails at a = 7\nsrc/Check.antt:1:1: DependsOnUnadmitted")
        model = Scripted("no code", self.GOOD, self.GOOD)
        proof, prove = self.attempts(model, refused, refused, (True, ""))
        self.assertTrue(proof.proven)
        self.assertEqual(prove.call_count, 3)  # the answer without code never reached the checker
        self.assertIn("the goal fails at a = 7", model.sent[2][-1]["content"])
        self.assertNotIn("Check.antt", model.sent[2][-1]["content"])
        self.assertEqual(proof.cost, 1.5)

    def test_gives_up(self):
        proof, _ = self.attempts(Scripted(self.GOOD, self.GOOD), *[(False, "x")] * 4)
        self.assertFalse(proof.proven)

    def test_the_contract_is_in_the_prompt(self):
        model = Scripted(self.GOOD)
        self.attempts(model, (True, ""))
        self.assertIn("((b < a) → (out ≡ a))", model.sent[0][0]["content"])


@needs_antt
class Proofs(unittest.TestCase):
    ADDER = Contract("adder", [Port("a", 4), Port("b", 4)], [Port("y", 4), Port("over", 1)], [
        {"when": "1", "then": {"y": "a + b", "over": "$signed(a) + $signed(b) > 7 || $signed(a) + $signed(b) < -8"}}])
    RIGHT = """over : ℕ → ℕ → Bool
over a b = if leb 8 a then leb 8 b && ltb (a + b) 24 else ltb b 8 && leb 8 (a + b)

model : ℕ → ℕ → ℕ × Bool
model a b = ((a + b) % 16, over a b)"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        replaced = mock.patch.object(antt, "BUILD", Path(folder.name))
        replaced.start()
        self.addCleanup(replaced.stop)

    def test_a_right_model_gives_the_key(self):
        self.assertTrue(write_model.check(self.ADDER, self.RIGHT).proven)
        self.assertEqual(antt.answer_key(self.ADDER), self.ADDER.expected())

    def test_a_long_key_comes_in_parts(self):
        contract = Contract("sum", [Port("a", 8), Port("b", 8)], [Port("y", 9)], [{"when": "1", "then": {"y": "a + b"}}])
        self.assertTrue(write_model.check(contract, "model : ℕ → ℕ → ℕ\nmodel a b = a + b").proven)
        self.assertEqual(antt.answer_key(contract), contract.expected())

    def test_the_saved_models_are_proven(self):
        for saved in sorted(DESIGNS.glob("*/model.antt")):
            circuit = saved.with_name(f"{saved.parent.name}.sv")
            contract = load_contract(saved.with_name("contract.json"), circuit.read_text())
            with self.subTest(circuit.name):
                self.assertTrue(write_model.check(contract, saved.read_text()).proven)
                self.assertEqual(antt.answer_key(contract), contract.expected())

    def test_refuses_a_wrong_model(self):
        verdict = write_model.check(self.ADDER, self.RIGHT.replace("ltb (a + b) 24", "ltb (a + b) 23"))
        self.assertFalse(verdict.proven)
        self.assertIn("Model.antt", write_model.complaints(verdict.output))

    def test_refuses_holes_and_axioms(self):
        for text in (self.RIGHT.replace("% 16, over a b", "% 16, ?"), self.RIGHT + "\n\naxiom magic : (a b : ℕ) → a ≡ b"):
            self.assertFalse(write_model.check(self.ADDER, text).proven)

    def test_reads_the_rules_as_we_do(self):
        """For random contracts and inputs, AnTT proves that the expected output is right and that another one is not."""
        choose, contracts, text = random.Random(1), [], ""
        while len(contracts) < 20:
            when = expression(choose, 2)
            rules = [{"when": test, "then": {"y": expression(choose, 2), "z": expression(choose, 2)}}
                     for test in (when, f"!({when})")]
            try:
                contracts.append(Contract("mix", [Port("a", 4), Port("b", 4), Port("c", 1)], [Port("y", 3), Port("z", 1)],
                                          rules))
            except RuleError:  # most random rules have a comparison that could wrap around
                continue
        for number, contract in enumerate(contracts):
            text += antt.contract_module(contract).split("\n\n", 1)[1].replace("Contract", f"Contract{number}")
            for index in choose.sample(range(512), 5):
                word = contract.expected()[index]
                for name, value in (("right", word), ("wrong", word ^ choose.randrange(1, 16))):
                    says = (f"Contract{number} {index >> 5} {index >> 1 & 15} {'true' if index & 1 else 'false'} "
                            f"({value >> 1}, {'true' if value & 1 else 'false'})")
                    text += f"\n{name}-{number}-{index} : {says}{' → ⊥' if name == 'wrong' else ''}\n"
                    text += f"{name}-{number}-{index}{' bad' if name == 'wrong' else ''} = grind\n"
        verdict = antt.check_project("mix", {"Rules": antt.imports(text) + "\n" + text})
        self.assertTrue(verdict.proven)
        self.assertIn("src/Rules.antt: 220 declaration(s) admitted, 0 rejected, 0 with holes", verdict.output)

    def test_knows_the_width_of_bit_operations(self):
        contract = Contract("logic", [Port("a", 6), Port("b", 6)], [Port("y", 6)],
                            [{"when": "a > b", "then": {"y": "a ^ b"}}, {"when": "a <= b", "then": {"y": "a | b"}}])
        model = "model : ℕ → ℕ → ℕ\nmodel a b = if ltb b a then bit_xor a b else bit_or a b"
        self.assertTrue(write_model.check(contract, model).proven)


class ContractsWithMemory(unittest.TestCase):
    def test_counts_and_lists(self):
        contract, _ = queue()
        moments = [{"wr_en": 1, "wr_data": 7, "rd_en": 0, "full": 0, "empty": 1}, {"wr_en": 1, "wr_data": 8, "rd_en": 1, "full": 0, "empty": 0},
                   {"wr_en": 1, "wr_data": 9, "rd_en": 0, "full": 1, "empty": 0}, {"wr_en": 0, "wr_data": 1, "rd_en": 1, "full": 0, "empty": 0}]
        self.assertEqual(history(contract, moments), [
            ({"writes": 0, "reads": 0}, {"written": []}), ({"writes": 1, "reads": 0}, {"written": [7]}),
            ({"writes": 2, "reads": 1}, {"written": [7, 8]}), ({"writes": 2, "reads": 1}, {"written": [7, 8]})])

    def test_refuses_what_it_cannot_use(self):
        source = (DESIGNS / "fifo8/fifo8.sv").read_text()
        right = json.loads((DESIGNS / "fifo8/contract.json").read_text())
        for part, value in (("clock", "ck"), ("reset", "wr_data"), ("counts", {"full": "wr_en"}), ("counts", {"writes": "wr_en + x"}),
                            ("lists", {"written": {"at": "clk", "word": "wr_data"}}), ("rules", right["rules"][:1])):
            with self.subTest(part), self.assertRaises(RuleError):
                ClockedContract(source, right | {part: value})

    def test_says_what_a_person_approves(self):
        self.assertIn("| `rd_data` | `written[reads]` when `!empty`, otherwise anything |", queue()[0].markdown())


class Facts(unittest.TestCase):
    RUN = [[State({"writes": 3, "reads": 1}, {"entries": [69, 56, 94]}, {"count": 3, "en": 0}, {"mem": [garbage, 69, 56, 94]})]
           for garbage in (5, 7)]  # two simulations, which differ in a word that was never written

    def test_true_facts(self):
        for fact in ("s.count ≡ writes past % 16", "s.en ≡ false", "reads past ≤ writes past × writes past ≤ reads past + 8",
                     "(k : ℕ) → reads past ≤ k → k < writes past → s.mem ((k + 1) % 4) ≡ entries past k",
                     "reads past - 5 ≡ 0", "2 + 3 * 4 ≡ 14", "(s.en ≡ true) ↔ (writes past ≡ 4)", "s.en ≡ true ⊎ eqb (reads past) 1 ≡ true"):
            with self.subTest(fact):
                self.assertIsNone(false_in(fact, self.RUN))

    def test_says_where_a_fact_is_false(self):
        step, why = false_in("(k : ℕ) → k < writes past → s.mem (k % 4) ≡ entries past k", self.RUN)
        self.assertEqual(step, 1)
        for part in ("for k = 0", "s.mem (k % 4) is ?", "69 is at address 1, not at 0", "There writes past is 3 and reads past is 1",
                     "s.mem has the words ?, 69, 56, 94",
                     "the right words are at address 1 for k = 0, 2 for k = 1, 3 for k = 2"):
            self.assertIn(part, why)

    def test_leaves_the_rest_to_the_checker(self):
        for fact in ("s.full ≡ true", "s.count ≡ 3 ≡ 4", "s.mem 9 ≡ 0", "s.count -> 0", "s.count ≡ 7 / 0"):
            self.assertIsNone(false_in(fact, self.RUN))

    def test_reads_an_answer(self):
        answer = "```antt\nantt\nInvariant past s = (a ≡ b) × (c <\n  d)  -- a comment\n(k : ℕ) → k < 3 →\n  f k ≡ g k\na ≡ b\n```"
        self.assertEqual(invariant.facts_of(answer), ["a ≡ b", "c < d", "(k : ℕ) → k < 3 → f k ≡ g k"])
        with self.assertRaises(write_model.Rejected):
            invariant.facts_of("a ≡ b")

    def test_reads_a_sequence(self):
        contract, _ = queue()
        answer = '```json\n[{"times": 2, "inputs": {"wr_en": true, "wr_data": "0x1f", "rst": 0}}, {"times": 1, "inputs": {}}]\n```'
        self.assertEqual(invariant.sequence_in(answer, contract), [(1, 31, 0)] * 2 + [(0, 0, 0)])
        self.assertIsNone(invariant.sequence_in("```antt\na ≡ b\n```", contract))
        for wrong in ('[{"times": 1, "inputs": {"wr_data": 256}}]', '[{"times": 1, "inputs": {"full": 1}}]', "[1]", "[]", "{",
                      '[{"times": 1000000000, "inputs": {}}]'):
            with self.subTest(wrong), self.assertRaises(write_model.Rejected):
                invariant.sequence_in(f"```json\n{wrong}\n```", contract)


@needs_verilator
class Sequences(unittest.TestCase):
    def test_finds_the_shortest_failure(self):
        contract, source = queue(lambda source: source.replace("if (wr_en && !full) mem", "if (wr_en) mem"))
        with Tester(contract, source) as tester:
            result = tester.test(sequences=300)
        self.assertEqual(len(result.failure.steps), 10)  # nine writes, of which the last one is too much, and a look
        self.assertTrue(table(contract, result.failure).endswith("At edge 10, rd_data has to be 1."))

    def test_ports_may_have_the_names_of_the_testbench(self):
        source = """module toggle (input logic clk, input logic rst, input logic in, output logic line);
            always_ff @(posedge clk) if (rst) line <= 0; else if (in) line <= !line; endmodule"""
        contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "counts": {"show": "in"}, "rules": [
            {"then": {"line": "show"}}]})
        with Tester(contract, source) as tester:
            self.assertIsNone(tester.test(sequences=20).failure)

    def test_a_circuit_without_other_inputs(self):
        source = """module count (input logic clk, input logic rst, output logic [3:0] q);
            always_ff @(posedge clk) if (rst) q <= 0; else q <= q + 1; endmodule"""
        contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "counts": {"n": "1"}, "rules": [{"then": {"q": "n"}}]})
        with Tester(contract, source) as tester:
            self.assertIsNone(tester.test(sequences=20).failure)
        with Tester(contract, source.replace("q + 1", "q + (q == 9 ? 2 : 1)")) as tester:
            failure = tester.test(sequences=20).failure
        self.assertEqual((len(failure.steps), failure.wrong), (11, {"q": 10}))

    def test_a_correct_circuit_passes(self):
        contract, source = queue()
        with Tester(contract, source) as tester:
            self.assertEqual(tester.test(sequences=300).failing, 0)


@needs_antt
@needs_verilator
class ProofsOfCircuits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        replaced = mock.patch.object(antt, "BUILD", Path(folder.name))
        replaced.start()
        self.addCleanup(replaced.stop)

    def search(self, source, contract, *answers):
        circuit, model = Circuit(source, contract.name, contract.clock), Scripted(*answers)
        with Tester(contract, source, circuit.inside()) as tester:
            return invariant.find_facts(model, invariant.Induction(contract, circuit), source, tester, len(answers)), model

    def test_the_saved_facts_are_proven(self):
        for circuit, rules, facts in (("fifo8/fifo8.sv", "fifo8/contract.json", "fifo8/facts.antt"),
                                      ("lab9Queue/fixed.sv", "lab9Queue/contract.json", "lab9Queue/facts.antt"),
                                      ("lab9Queue/lab9Queue.sv", "lab9Queue/reads.json", "lab9Queue/reads.antt")):
            source = (DESIGNS / circuit).read_text()
            contract = load_contract(DESIGNS / rules, source)
            with self.subTest(circuit):
                induction = invariant.Induction(contract, Circuit(source, contract.name, contract.clock))
                findings = induction.settle(invariant.facts_in((DESIGNS / facts).read_text()))
                self.assertTrue(findings.proven)
                self.assertEqual(findings.refused, [])

    def test_no_proof_for_a_buggy_circuit(self):
        good, buggy = versions_of(DESIGNS / "fifo8")
        contract, facts = queue()[0], invariant.facts_in((DESIGNS / "fifo8/facts.antt").read_text())
        for name, source in buggy.items():
            with self.subTest(name):
                self.assertFalse(invariant.Induction(contract, Circuit(source, "fifo8", "clk")).settle(facts).proven)

    def test_a_false_fact_goes_back_to_the_model(self):
        contract, source = queue()
        right = (DESIGNS / "fifo8/facts.antt").read_text()
        search, model = self.search(source, contract, f"```antt\n{right.replace('k % 8', '(k + 1) % 8')}\n```", f"```antt\n{right}\n```")
        self.assertTrue(search.proven)
        self.assertEqual([len(findings.false) for findings in search.findings], [1, 0])
        self.assertIn("false in the example run", model.sent[1][-1]["content"])

    def test_a_simulation_has_to_confirm_a_failure(self):
        contract, source = queue(lambda source: versions_of(DESIGNS / "fifo8")[1][
            "The queue drops its bytes after 256 clock edges without a read"])
        answers = [f'```json\n[{{"times": 1, "inputs": {{"wr_en": 1}}}}, {{"times": {times}, "inputs": {{}}}}]\n```' for times in (200, 300)]
        search, model = self.search(source, contract, *answers)
        for part in ("The outputs are right", "idle is 200"):
            self.assertIn(part, model.sent[1][-1]["content"])
        self.assertFalse(search.proven)
        self.assertEqual(len(search.failure.steps), 257)

    def test_the_translation_does_the_same_as_the_simulation(self):
        """For a circuit with every operator. The comparison also has to notice a circuit that differs in one register."""
        choose, names = random.Random(2), [f"r{number}" for number in range(24)]
        lines = [f"{name} <= rst ? '0 : {expression(choose, 3)};" for name in names]
        source = f"""module mix (
            input logic clk,
            input logic rst,
            input logic [3:0] a,
            input logic [3:0] b,
            input logic c,
            output logic [4:0] y
        );
            logic [4:0] {", ".join(names)};
            assign y = {" ^ ".join(names)};
            always_ff @(posedge clk) begin {" ".join(lines)} end
        endmodule"""
        contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "rules": [{"then": {"y": "0"}}]})
        circuit, other = (Circuit(text, "mix", "clk") for text in (source, source.replace("r7 <= rst ? '0", "r7 <= rst ? '1")))
        with Tester(contract, source, circuit.inside()) as tester:
            self.assertEqual(invariant.Induction(contract, circuit).compare(tester.example), "")
            with self.assertRaises(NetlistError):
                invariant.Induction(contract, other).compare(tester.example)

    def test_a_register_set_with_equals(self):
        """Another block may see its new value too early in a simulation, but never in the netlist."""
        source = """module delay (input logic clk, rst, input logic [3:0] a, output logic [3:0] z);
            logic [3:0] first, sum;
            keep a_kept (.clk, .a, .first);
            always_ff @(posedge clk) begin
                sum = first ^ 4'd1;
                z <= rst ? '0 : sum;
            end
        endmodule
        module keep (input logic clk, input logic [3:0] a, output logic [3:0] first);
            always_ff @(posedge clk) first = a;
        endmodule"""
        contract = ClockedContract(source, {
            "clock": "clk", "reset": "rst", "counts": {"edges": "1"}, "lists": {"inputs": {"at": "edges", "word": "a"}},
            "rules": [{"when": "edges >= 2", "then": {"z": "inputs[edges - 2] ^ 1"}}]})
        circuit = Circuit(source, "delay", "clk")
        self.assertEqual(set_at_once(source), {"sum": [5], "first": [10]})
        self.assertEqual([circuit.keeps(name) for name in ("sum", "first")], [False, True])
        inside = circuit.inside(netlist=True)
        self.assertEqual(inside, {"a_kept_first": "\\a_kept.first "})
        with Tester(contract, circuit.verilog, inside) as tester:
            self.assertEqual(tester.inside, inside)
            self.assertEqual(tester.test(sequences=200).failing, 0)
            self.assertEqual(invariant.Induction(contract, circuit).compare(tester.example), "")

    def test_an_undefined_value_may_be_anything(self):
        """One that the queue never uses doesn't matter. One that the outputs show can't be compared or proven."""
        facts = invariant.facts_in((DESIGNS / "fifo8/facts.antt").read_text())
        for when, unused in (("empty", True), ("rd_ptr[2]", False)):
            contract, source = queue(lambda source: source.replace("<= rd_ptr + 1'b1", f"<= {when} ? 'x : rd_ptr + 1'b1"))
            circuit = Circuit(source, "fifo8", "clk")
            induction = invariant.Induction(contract, circuit)
            with self.subTest(when), Tester(contract, source, circuit.inside()) as tester:
                self.assertEqual(circuit.unknowns, 1)
                self.assertEqual(induction.compare(tester.example), "" if unused else "a value in the circuit is undefined")
                self.assertEqual(induction.settle(facts).proven, unused)

    def test_refuses_what_it_cannot_translate(self):
        """Two always blocks that write to one memory, a latch, and a register at the other clock edge."""
        for wrong in ("always_ff @(posedge clk) if (wr_en) mem[0] <= 0;", "logic x; always_latch if (wr_en) x = rd_en; assign empty = x;",
                      "logic x; always_ff @(negedge clk) x <= rd_en; assign empty = x;"):
            _, source = queue(lambda source: re.sub(r"assign empty .*", "", source).replace("endmodule", f"{wrong}\nendmodule"))
            with self.subTest(wrong), self.assertRaises(NetlistError):
                Circuit(source, "fifo8", "clk")


class Bugs(unittest.TestCase):
    def test_each_edit_fits_one_place(self):
        for folder in DESIGNS.iterdir():
            if (folder / "bugs.json").exists():
                good, buggy = versions_of(folder)
                self.assertGreaterEqual(len(buggy), 7)
                self.assertNotIn(good, buggy.values())
        with self.assertRaises(ValueError):
            Bug("two places", (("sel", "0"),)).plant(MODULE)

    def test_a_wrong_key_gets_no_credit_for_its_false_alarms(self):
        good, buggy = ["0", "1"], {"stuck at 1": ["1", "1"]}
        self.assertEqual(score([0, 1], good, buggy).missed, [])
        wrong = score([1, 0], good, buggy)  # it reports input 1, where the buggy circuit is right
        self.assertEqual((wrong.wrong_entries, wrong.false_alarm, wrong.missed), (2, True, ["stuck at 1"]))


@needs_verilator
class Simulation(unittest.TestCase):
    def test_correct_and_buggy_circuit(self):
        self.assertEqual(simulate(*GATE, MODULE, KEY).failures, 0)
        result = simulate(*GATE, MODULE.replace("y[sel]", "y[~sel]"), KEY)
        self.assertEqual((result.cases, result.failures), (8, 4))
        self.assertEqual(result.first, {"inputs": {"en_n": 0, "sel": 0}, "expected": {"y": 14}, "got": {"y": 7}})

    def test_refuses_an_incomplete_key(self):
        with self.assertRaises(ValueError):
            simulate(*GATE, MODULE, KEY[:-1])

    def test_a_latch_fails(self):
        """In order, the old value that this circuit holds is always the right one."""
        source = "module hold (input logic s, input logic a, output logic y); always_latch if (!s) y = a; endmodule"
        result = simulate(*read_ports(source), source, [0, 1, 1, 1])
        self.assertTrue(result.failures and result.unsteady)
        self.assertIn("has memory", str(result))

    def test_finds_memory_without_a_test(self):
        ports = "module one (input logic s, input logic a, output logic y);"
        for body, memory in (("always_latch if (s) y = a;", "a latch"), ("always_comb if (s) y = a;", "a latch for y"),
                             ("always_ff @(posedge s) y <= a;", "a register"), ("assign y = s && a;", ""),
                             ("always_comb case (s) 0: y = a; 1: y = !a; endcase", "")):
            self.assertEqual(as_built(f"{ports} {body} endmodule", "one").memory, memory)

    def test_an_undefined_output_fails_whatever_the_key_says(self):
        ports = "module free (input logic a, output logic y);"
        for body in ("always_comb if (a) y = 1'bx; else y = 0;", "logic free; assign y = a && free;"):
            for wanted in (0, 1):
                source = f"{ports} {body} endmodule"
                self.assertEqual(simulate(*read_ports(source), source, [0, wanted]).failures, 1)

    def test_an_undriven_output_fails(self):
        self.assertEqual(simulate(*GATE, MODULE.replace("y = 4'b1111;", "y = 4'bz111;"), KEY).failures > 0, True)


if __name__ == "__main__":
    unittest.main()
