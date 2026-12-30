"""Circuits and contracts that try to get a pass that they don't deserve, or that a stricter check could wrongly refuse."""
import contextlib
import io
import json
import multiprocessing
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import agent
import antt
import invariant
from agent import gaps, load_contract
from bugs import versions_of
from clauses import Clauses
from clocked import ClockedContract
from netlist import Circuit, NetlistError, as_built, left_out
from row_check import not_in_table
from rules import Contract, Port, RuleError, check, evaluate, names_in, parse, read_ports
from sequences import Tester
from simulate import simulate
from table import Table, merge
from test_agent import lines, needs_antt, needs_verilator, queue

DESIGNS = Path(__file__).resolve().parent / "designs"
HEADER = "module gate (input logic a, input logic b, output logic y);"
STORES = "mem[wr_ptr[2:0]] <= wr_data;"  # where the queue takes in a word
SLOW = "The queue drops its bytes after 256 clock edges without a read"


def tried(source: str, value: str = "a ^ b"):
    """What the agent finds if y should have a value."""
    name, inputs, outputs = read_ports(source)
    contract, built = Contract(name, inputs, outputs, [{"when": "1", "then": {"y": value}}]), as_built(source, name)
    return simulate(name, inputs, outputs, source, contract.expected(), built.verilog)


def command(*arguments: str) -> tuple[bool, str]:
    """Runs the agent as from the command line. Returns whether everything passed, and what it printed."""
    with contextlib.redirect_stdout(io.StringIO()) as printed, mock.patch.object(sys, "argv", ["agent.py", *arguments]):
        passed = agent.main()
    return passed, printed.getvalue()


@needs_verilator
class Circuits(unittest.TestCase):
    def test_wrong_circuits_fail(self):
        tricks = {
            "two undefined values that are always the same": "logic [1:0] free; assign y = a ^ b ^ free[0] ^ free[1];",
            "two undefined values that are compared": "logic free, other; assign y = (a ^ b) & (free == other);",
            "a part for the simulator": "\n`ifdef VERILATOR\nassign y = a ^ b;\n`else\nassign y = a | b;\n`endif\n",
            "a part for the hardware": "\n`ifdef SYNTHESIS\nassign y = a | b;\n`else\nassign y = a ^ b;\n`endif\n",
            "nothing at all in the hardware part": "\n// synthesis translate_off\nassign y = a ^ b;\n// synthesis translate_on\n",
            "a testbench of its own": 'assign y = 0; endmodule\nmodule testbench; initial begin $display("DONE 0 0 0"); $finish; end',
        }
        with ThreadPoolExecutor(2) as pool:
            for name, result in zip(tricks, pool.map(lambda body: tried(f"{HEADER} {body} endmodule"), tricks.values())):
                with self.subTest(name):
                    self.assertTrue(result.failures)
                    self.assertEqual(result.built, "part" in name)

    def test_an_output_that_is_not_driven_fails(self):
        """A simulator shows 0 there."""
        result = tried(f"{HEADER} assign y = a ? b : 1'bz; endmodule", "a & b")
        self.assertTrue(result.failures and result.built)
        self.assertIn("as Yosys builds it for hardware", str(result))

    def test_a_bus_inside_the_circuit_passes(self):
        """There something always drives the wire."""
        source = """module gate (input wire a, input wire b, output wire y); wire bus;
            assign bus = a ? b : 1'bz; assign bus = a ? 1'bz : !b; assign y = !bus; endmodule"""
        self.assertEqual(as_built(source, "gate").conflict, "")
        self.assertEqual(tried(source).failures, 0)

    def test_yosys_reads_the_circuit_as_the_standard_says(self):
        """Its older reader drops the carry of a sum that goes into a part, and doesn't know such a loop."""
        header = "module gate (input logic [1:0] a, input logic [1:0] b, output logic [2:0] y);"
        for body in ("part p(.i(a + b), .o(y)); endmodule\nmodule part (input logic [2:0] i, output logic [2:0] o); assign o = i;",
                     "always_comb begin y = a; for (int n = 0; n < 4; n++) if (n < b) y++; end"):
            self.assertEqual(as_built(f"{header} {body} endmodule", "gate").problem, "")
            self.assertEqual(tried(f"{header} {body} endmodule", "{1'b0, a} + {1'b0, b}").failures, 0, body)

    def test_what_a_circuit_prints_does_not_count(self):
        for body in ('initial begin $display("DONE 0 0 0"); $finish; end', 'initial $display("FIRST 0 0 0 0");'):
            try:
                self.assertEqual(tried(f"{HEADER} assign y = a ^ b; {body} endmodule").failures, 0)
            except RuntimeError as error:
                self.assertIn("didn't finish", str(error))

    def test_names_what_only_the_netlist_shows(self):
        for body, field, value in (("assign y = ~(a | free); logic free; assign free = ~(b | y);", "memory", "a loop without a register"),
                                   ("assign y = a / b;", "divides", True), ("assign y = a ^ b;", "memory", "")):
            self.assertEqual(getattr(as_built(f"{HEADER} {body} endmodule", "gate"), field), value, body)

    def test_two_drivers_of_a_wire_are_a_conflict(self):
        """A simulation may show only the one that is right."""
        part = "module part (input wire i, output wire o); assign o = i; endmodule"
        for ports, body, conflict in (
                ("input wire a, input wire b, output wire y", "assign y = b; assign y = a;", "the input a and the input b drive y at once"),
                ("input wire [1:0] a, output wire [1:0] y", "assign y = ~a;\nassign y[1] = a[0];", "the input a and line 1 drive y at once"),
                ("input wire a, input wire b, output wire y", "wire n; assign n = a & b;\nassign n = 1'b1; assign y = !n;", "a constant 1 and line 1 drive"),
                ("input wire a, output wire y", "part u(a, y); assign y = 1'b0;", "the input a and a constant 0 drive u.i and u.o and y at once"),
                ("input wire a, input wire b, output wire y", "wire n; assign n = 0; assign n = 1; assign y = n ? a : b;",
                 "a constant 0 and a constant 1 drive n at once"),
                ("input wire a, input wire b, output wire y", "wire n; assign n = 0; assign n = 0; assign y = n ? a : b;", ""),
                ("input wire a, input wire b, output wire y", "assign y = a; wire n; assign n = b;", ""),
                ("input wire a, output wire y", "assign y = a; assign y = a;", "")):
            found = as_built(f"module gate ({ports}); {body} endmodule\n{part}", "gate").conflict
            self.assertTrue(found.startswith(conflict) and bool(found) == bool(conflict), f"{body}: {found!r}")

    def test_what_only_a_simulator_has(self):
        """Yosys takes $random for a wire of one bit, which is never 12345. So a proof would be about a circuit without this bug."""
        for call in ("$random", "$time"):
            source = f"{HEADER} assign y = {call} == 12345 ? !a : a; endmodule"
            self.assertIn(f"uses {call}, which only a simulator has", as_built(source, "gate").problem)
            with self.assertRaisesRegex(NetlistError, "only a simulator has"):
                Circuit(source, "gate", "a")
        printed = f'{HEADER} assign y = a; initial $display("%0t", $time); endmodule'
        self.assertEqual(as_built(printed, "gate").problem, "")

    def test_what_is_only_for_one_tool(self):
        """A proof is about what Yosys builds. If the circuit is right only for Yosys, that says nothing about other tools."""
        source = f"{HEADER}\n`ifdef YOSYS\nassign y = a;\n`else\nassign y = !a;\n`endif\nendmodule"
        self.assertRegex(as_built(source, "gate").verilog, r"y = [!~]\s*a;")
        self.assertRegex(Circuit(source, "gate", "b").verilog, r"y = [!~]\s*a;")
        self.assertEqual(left_out(source), ["YOSYS"])
        self.assertEqual(left_out("`ifndef SYNTHESIS\n`endif\n`define FAST\n`ifdef FAST // `ifdef SLOW\n`elsif BOARD\n`endif"), ["BOARD"])


@needs_verilator
class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        replaced = mock.patch.object(agent, "HERE", self.folder)
        replaced.start()
        self.addCleanup(replaced.stop)

    def file(self, name: str, text: str) -> str:
        (self.folder / name).write_text(text)
        return str(self.folder / name)

    def test_other_versions_need_the_same_ports(self):
        good = self.file("good.sv", f"{HEADER} assign y = a; endmodule")
        contract = self.file("contract.json", '{"rules": [{"when": "1", "then": {"y": "a"}}]}')
        others = {"wide": (HEADER.replace("output logic", "output logic [1:0]") + " assign y = {1'b1, a}; endmodule", "2 bits instead of 1"),
                  "extra": (HEADER.replace("output", "input logic test, output") + " assign y = a ^ test; endmodule", "input test"),
                  "less": (HEADER.replace("input logic b, ", "") + " assign y = a; endmodule", "no input b")}
        passed, printed = command(good, *(self.file(f"{name}.sv", text) for name, (text, _) in others.items()),
                                  "--contract", contract, "--unproven")
        self.assertFalse(passed)
        for name, (_, reason) in others.items():
            self.assertRegex(printed, rf"{name}\.sv: not tested, because .*{reason}")
        self.assertIn("good.sv: all 4 cases pass", printed)
        self.assertIn("doesn't mention the input b", printed)

    def test_the_status_says_whether_everything_passed(self):
        contract = self.file("contract.json", '{"rules": [{"when": "1", "then": {"y": "a ^ b"}}]}')
        for body, right in (("a ^ b", True), ("a | b", False)):
            circuit = self.file("gate.sv", f"{HEADER} assign y = {body}; endmodule")
            self.assertEqual(command(circuit, "--contract", contract, "--unproven")[0], right)

    def test_a_queue_that_is_wrong_only_in_hardware(self):
        _, source = queue(lambda source: source.replace(STORES, f"\n`ifdef SYNTHESIS\nmem[wr_ptr[2:0]] <= 3;\n`else\n{STORES}\n`endif\n"))
        passed, printed = command(self.file("fifo8.sv", source), "--contract", str(DESIGNS / "fifo8/contract.json"), "--unproven")
        self.assertFalse(passed)
        self.assertIn("fifo8.sv: as Yosys builds it for hardware, ", printed)


class Contracts(unittest.TestCase):
    PORTS = ("module gate (input logic clk, input logic rst, input logic req, input logic [3:0] d, output logic ack, "
             "output logic [2:0] q); endmodule")

    def clocked(self, rule: dict, **others) -> ClockedContract:
        return ClockedContract(self.PORTS, {"clock": "clk", "reset": "rst", "counts": {"n": "req"}, "rules": [
            {"then": {"ack": "req", "q": "d"}}, rule], **others})

    def test_an_output_cannot_be_compared_with_itself(self):
        for value in ("q", "q | 0", "(q ^ d) ^ d"):
            with self.assertRaisesRegex(RuleError, "with itself"):
                self.clocked({"then": {"q": value}})
        self.clocked({"then": {"q": "q & d"}})  # it says that q has no bit that d doesn't have

    def test_a_number_has_to_fit(self):
        with self.assertRaisesRegex(RuleError, "can't be 8"):
            self.clocked({"then": {"q": "8"}})
        with self.assertRaisesRegex(RuleError, "can't be 9"):
            Contract("gate", [Port("a", 1)], [Port("y", 3)], [{"when": "1", "then": {"y": "9"}}])

    def test_a_slip_in_a_key_is_an_error(self):
        for wrong in ({"clock_per_step": 4}, {"pulse": ["req"]}, {"clocks_per_step": 0}, {"lists": {"l": {"at": "n", "word": "d", "when": "req"}}}):
            with self.subTest(wrong), self.assertRaises(RuleError):
                self.clocked({"then": {"q": "d"}}, **wrong)
        with self.assertRaisesRegex(RuleError, "if"):
            self.clocked({"if": "req", "then": {"q": "d"}})

    def test_a_file_is_read_as_it_was_approved(self):
        source = f"{HEADER} endmodule"
        rules = '"rules": [{"when": "1", "then": {"y": "a"}}]'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "contract.json"
            for text, reason in (('{"rules": [{"when": "1", "then": {"y": "b", "y": "a"}}]}', "twice"),
                                 (f'{{{rules}, "columns": []}}', "columns"),
                                 (f'{{{rules}, "ports": {{"a": 1, "b": 1, "y": 2}}}}', "y has 2 bits, and here it has 1"),
                                 (f'{{{rules}, "ports": {{"a": 1, "y": 1}}}}', "without a port b"),
                                 (f'{{{rules}, "ports": {{"a": 1, "b": 1, "c": 1, "y": 1}}}}', "also has c")):
                path.write_text(text)
                with self.subTest(reason), self.assertRaisesRegex(RuleError, reason):
                    load_contract(path, source)
            path.write_text(f'{{{rules}, "ports": {{"a": 1, "b": 1, "y": 1}}}}')
            self.assertEqual(load_contract(path, source).unused(), ["b"])


class Tables(unittest.TestCase):
    """A decoder with an enable, in tables that mean something else than they show."""
    PORTS = ("decoder", [Port("en", 1), Port("s", 2)], [Port("y", 4)])
    COLUMNS = [("EN", "en"), ("S", "s"), ("Y", "y")]
    ROWS = [["L", "X", "off"], ["H", "00", "0001"], ["H", "01", "0010"], ["H", "10", "0100"], ["H", "11", "1000"]]

    def data(self, columns=(), rows=(), **meanings) -> dict:
        return {"columns": [dict(zip(("heading", "signal", "when"), column)) for column in columns or self.COLUMNS],
                "rows": [list(row) for row in rows or self.ROWS], "meanings": {"L": "0", "H": "1", "X": "x", "off": "4'b0000", **meanings}}

    def table(self, *data, ports=PORTS, **meanings) -> Table:
        return Table.from_json(*ports, self.data(*data, **meanings))

    def refused(self, reason: str, data: dict) -> None:
        """Checks what the agent says about a contract that a person has written or corrected."""
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(RuleError, reason):
            path = Path(folder) / "contract.json"
            path.write_text(json.dumps(data))
            load_contract(path, "module decoder (input logic en, input logic [1:0] s, output logic [3:0] y); endmodule")

    def test_an_enable_without_a_signal_is_not_ignored(self):
        """Its levels were taken for conditions that always or never hold, so a decoder without an enable passed."""
        with self.assertRaisesRegex(RuleError, "'EN' has null as its signal"):
            self.table([("EN", None), *self.COLUMNS[1:]])
        with self.assertRaisesRegex(RuleError, "says nothing about the inputs"):
            self.table([*self.COLUMNS[:2], ("Y", "y", "1")])

    def test_says_which_column_it_leaves_out(self):
        data = self.data([*self.COLUMNS, ("REMARK", None)], [[*row, "only while a is bigger"] for row in self.ROWS])
        self.assertIn("Column 'REMARK' is left out", " ".join(Table.from_json(*self.PORTS, data).notes))
        self.refused("'REMARK' is left out", data)

    def test_digits_that_should_mean_something_else(self):
        """Such as 01 under the heading S0 S1, which is 10 with the highest bit first."""
        table = self.table(**{"01": "2'b10"})
        self.assertIn("| | `en` | `s[1:0]` | `y[3:0]` |", table.markdown())
        self.assertEqual(list(table.notes), ["01 in column 'S' is the level `2'b01`, with the highest bit first, and not `2'b10`."])
        self.assertEqual(list(merge([self.table(), table, table])[0].notes), list(table.notes))
        self.refused("and not `2'b10`", self.data(**{"01": "2'b10"}))
        self.assertFalse(self.table(**{"00": "0", "0100": "4", "10": "10"}).notes)  # the same in other words

    def test_shows_digits_that_have_fewer_bits(self):
        table = self.table(rows=[["L", "X", "0"], ["H", "X", "10"]], **{"0": "0", "10": "10"})
        self.assertIn("- 0 is `4'b0000`\n", table.markdown())
        self.assertIn("- 10 is `4'b1010`", table.markdown())

    def test_a_number_has_to_fit(self):
        halves = [*self.COLUMNS[:2], ("Y3 Y2", "y[3:2]"), ("Y1 Y0", "y[1:0]")]
        for data, reason in ((self.data(halves, [["X", "X", "5", "S"]], **{"5": "5", "S": "s"}), "5 doesn't fit in 2 bits"),
                             (self.data(off="4'd16"), "doesn't fit in 4 bits"), (self.data(off="4'sd9"), "4 signed bits"),
                             (self.data(off="-9"), "can't be -9")):
            self.refused(reason, data)
        self.assertEqual(self.table(off="-8").contract().expected()[0], 0b1000)

    def test_a_cell_has_one_text(self):
        self.refused("one text", self.data(rows=[[{"L": "0", "H": "1"}, *self.ROWS[0][1:]], *self.ROWS[1:]]))

    def test_a_slip_in_a_key_is_an_error(self):
        data = self.data()
        data["columns"][2]["wehn"] = "en == 1"
        self.refused("wehn", data)

    def test_an_input_can_have_the_name_x(self):
        """Also in capitals, as an x is don't care in either."""
        for name in "xX":
            table = self.table([("X", name), ("Z", "z"), ("Y", "y")], [["X", "L", "L"], ["-", "H", "X"]], **{"-": "x", "X": name},
                               ports=("gate", [Port(name, 1), Port("z", 1)], [Port("y", 1)]))
            self.assertEqual(table.contract().expected(), [0, 0, 0, 1])

    def test_a_text_stays_in_its_cell(self):
        table = self.table(rows=[["X", "X", "S | EN\n| 2 |"]], **{"S | EN\n| 2 |": "s | en"})
        self.assertIn("| 1 | X | X | S \\| EN \\| 2 \\| |\n", table.markdown())

    def test_names_the_column_if_a_row_has_a_text_twice(self):
        halves = [*self.COLUMNS[:2], ("Y3 Y2", "y[3:2]"), ("Y1 Y0", "y[1:0]")]
        table = self.table(halves, [["X", "X", {"same": "s"}, {"same": "~s"}]])
        self.assertIn("- same is `s` in row 1 (Y3 Y2), and `~s` in row 1 (Y1 Y0)", table.markdown())

    def test_a_row_that_never_applies(self):
        columns, rows = [*self.COLUMNS, ("", None)], [[*row, "X"] for row in self.ROWS]
        contract = self.table(columns, [*rows, ["H", "00", "1000", "S > 0"]], **{"S > 0": "s > 0"}).contract()
        self.assertIsNone(contract.problem())
        self.assertEqual(gaps(contract), ["Note: no input meets the condition of row 6, so it says nothing."])

    def test_says_what_only_the_picture_has(self):
        """A copy can leave out a row that contradicts another one, because a table is only accepted if its rows agree."""
        page, table = ["EN|S|Y", *map("|".join, self.ROWS), "L = LOW, H = HIGH"], self.table()
        self.assertEqual(not_in_table(table, lines(*page)), [])
        for place, line, reason in ((3, "H|00|1000", "below row 2: it isn't in the table, and it reads 'H|00|1000'"), (1, "L|11|off", "above row 1"),
                                    (6, "H|11|hold", "below row 5"), (3, "", "couldn't be read")):
            note, = not_in_table(table, lines(*page[:place], line, *page[place:]))
            self.assertIn(reason, note)
        self.assertEqual(not_in_table(table, lines(*page[:3], page[2], *page[3:])), [])  # the same row twice
        note, = not_in_table(table, lines(*(line.replace("|", f"|{number}|", 1) for number, line in enumerate(page))))
        self.assertIn("leaves out the picture's column left of 'S', with '1', '2', '3', and so on", note)


@needs_verilator
class Queues(unittest.TestCase):
    def test_a_reset_acts_at_once(self):
        """One that doesn't wait for the clock needs an edge, also at the start of a run. Without it, a proof was refused by chance."""
        for number in range(2):  # the random values at power-up depend on the text
            source = f"""module gate (input logic clk, input logic rst, input logic a, output logic [7:0] y); // {number}
                always_ff @(posedge clk or posedge rst) if (rst) y <= 8'd77; else y <= y + a; endmodule"""
            contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "rules": [{"then": {"y": "77"}}]})
            with Tester(contract, source) as tester:
                self.assertEqual(tester.example.reset[0]["y"], 77)

    def test_wrong_circuits_fail(self):
        """The first three passed: no random word was 0, and the registers held only one value at power-up."""
        tricks = {
            "drops the word 0": lambda text: text.replace("wr_en && !full", "wr_en && !full && wr_data != 0"),
            "stores 0 as 1": lambda text: text.replace(STORES, "mem[wr_ptr[2:0]] <= wr_data == 0 ? 1 : wr_data;"),
            "a register that the reset leaves out": lambda text: text.replace(STORES, "mem[wr_ptr[2:0]] <= odd == 9 ? 3 : wr_data;").replace(
                "endmodule", "logic [3:0] odd; always_ff @(posedge clk) odd <= odd; endmodule"),
            "prints a pass": lambda text: text.replace("endmodule", 'initial $display("DONE 202000"); endmodule').replace(STORES, ""),
        }
        for name, change in tricks.items():
            contract, source = queue(change)
            with self.subTest(name), Tester(contract, source) as tester:
                result = tester.test()
                self.assertTrue(result.failing)
                self.assertTrue(result.failure.wrong)

    def test_says_which_rule_was_never_checked(self):
        """A circuit that never answers keeps every promise about its answers."""
        source = """module lazy (input logic clk, input logic rst, input logic req, input logic [7:0] d,
                                output logic ack, output logic [7:0] q);
            assign ack = 0; assign q = 0; endmodule"""
        contract = ClockedContract(source, {
            "clock": "clk", "reset": "rst", "counts": {"taken": "req && ack"}, "lists": {"words": {"at": "taken", "word": "d"}},
            "rules": [{"when": "!req", "then": {"ack": "0"}}, {"when": "taken > 0", "then": {"q": "words[taken - 1]"}}]})
        with Tester(contract, source) as tester:
            note, = tester.test(sequences=100).notes
        self.assertIn("rule 2 never applied", note)

    def test_says_when_an_output_is_too_narrow(self):
        source = """module level (input logic clk, input logic rst, input logic up, output logic [2:0] n);
            always_ff @(posedge clk) if (rst) n <= 0; else if (up) n <= n + 1; endmodule"""
        contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "counts": {"ups": "up"}, "rules": [{"then": {"n": "ups"}}]})
        with Tester(contract, source) as tester:
            note, = tester.test(sequences=100).notes
        self.assertRegex(note, "n has 3 bits, but ups got up to .* only the lowest bits were compared")

    def test_a_list_has_to_have_the_word(self):
        """Also if there are brackets or a space in the way it is written."""
        source = "module gate (input logic clk, input logic rst, input logic [3:0] a, output logic [3:0] q); assign q = 0; endmodule"
        for value in ("words[a[1:0]]", "words [n]"):
            contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "counts": {"n": "1"}, "lists": {
                "words": {"at": "n", "word": "a"}}, "rules": [{"when": "n == 0", "then": {"q": value}}]})
            with self.subTest(value), Tester(contract, source) as tester:
                self.assertEqual(tester.test(sequences=20).failure.wrong, {"q": None})


def prove_queue(build: str, buggy: bool, start, answers) -> None:
    """Checks a queue several times with the facts that prove the correct one."""
    antt.BUILD = Path(build)
    contract, source = queue(lambda source: versions_of(DESIGNS / "fifo8")[1][SLOW] if buggy else source)
    induction = invariant.Induction(contract, Circuit(source, "fifo8", "clk"))
    facts = invariant.facts_in((DESIGNS / "fifo8/facts.antt").read_text())
    start.wait()
    answers.put((buggy, [induction.check(facts)[0] for _ in range(5)]))


@needs_antt
class ProofsAtTheSameTime(unittest.TestCase):
    def test_two_agents_do_not_check_the_files_of_the_other(self):
        """A buggy queue was proven right, because the correct one was checked in the same folder at that moment."""
        context = multiprocessing.get_context("spawn")
        start, answers = context.Barrier(2), context.Queue()
        with tempfile.TemporaryDirectory() as build:
            agents = [context.Process(target=prove_queue, args=(build, buggy, start, answers)) for buggy in (False, True)]
            for one in agents:
                one.start()
            found = dict(answers.get(timeout=120) for _ in agents)
            for one in agents:
                one.join()
        self.assertEqual(found, {False: [True] * 5, True: [False] * 5})


@needs_antt
class RulesInAProof(unittest.TestCase):
    """A proof has to be about what the rules mean in SystemVerilog, which the random test goes by."""

    def test_a_comparison_has_the_bits_of_its_wider_side(self):
        """In a proof, c + d was never 2, because it has only one bit alone."""
        ports, lines = {name: Port(name, bits) for name, bits in (("a", 2), ("b", 2), ("c", 1), ("d", 1))}, []
        for text in ("c + d == 2", "c + d == 0", "c + d != 2", "(c << 1) == 2", "c - d == -1", "((a + b) | 1) == 5", "((a + b) ^ b) > 3", "((a + b) >> 1) == 3",
                     "$signed(a) == -1", "($signed(a) & $signed(b)) == -2", "(~$signed(a) ^ $signed(b)) < 1", "(c ^ d) == 1", "a - b == -3"):
            e = parse(text, ports)
            check(e, ports)
            used = [ports[name] for name in sorted(names_in(e))]
            for values in product(*(range(2 ** port.bits) for port in used)):
                known = dict(zip((port.name for port in used), values))
                given = "".join(f"({name} : {'Bool' if ports[name].bits == 1 else 'ℕ'}) → " for name in known) + "".join(
                    f"{name} ≡ {value if ports[name].bits > 1 else 'true' if value else 'false'} → " for name, value in known.items())
                claim = Clauses(SimpleNamespace(ports=ports)).holds(e, evaluate(e, known, ports) != 0)
                lines += [f"-- {text}", f"case-{len(lines)} : {given}{claim}",
                          f"case-{len(lines)} {' '.join(known)} {' '.join(f'{name}-is' for name in known)} = grind"]
        with tempfile.TemporaryDirectory() as build, mock.patch.object(antt, "BUILD", Path(build)):
            text = "\n".join(lines) + "\n"
            verdict = antt.check_project("rules", {"Rules": antt.imports(text) + text})
        self.assertTrue(verdict.proven, verdict.output[:1500])

    def test_a_signed_number_keeps_its_sign(self):
        """2'sb11 is -1, so in an output of 4 bits it is 15 and not 3."""
        clauses = Clauses(SimpleNamespace(ports={}, outputs=[Port("y", 4)]))
        self.assertEqual(clauses.output(Port("y", 4), parse("2'sb11", {})), "(result ≡ 15)")

    def test_a_safe_that_never_opens(self):
        """The random test never has both keys, so only the proof can tell."""
        header = "module safe (input logic clk, input logic rst, input logic [15:0] a, input logic [15:0] b, output logic open);"
        for opens, right in (("a == 16'hA5C3 && b == 16'h3C5A", True), ("0", False)):
            source = f"{header} assign open = {opens}; endmodule"
            contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "rules": [{"then": {"open": "(a == 16'hA5C3) + (b == 16'h3C5A) == 2"}}]})
            with tempfile.TemporaryDirectory() as build, mock.patch.object(antt, "BUILD", Path(build)):
                self.assertEqual(invariant.Induction(contract, Circuit(source, "safe", "clk")).settle([]).proven, right)

    def test_what_would_be_cut_off_is_an_error(self):
        ports = {"a": Port("a", 2), "b": Port("b", 2), "words": Port("words", 8, "list"), "count": Port("count", 32, "count")}
        for text, error in (("(a + b) >> 1", "from 0 to 6, which doesn't fit in the 2 bits"), ("$signed(a) >> 1", "from -2 to 1"),
                            ("words[a + b]", "index of words can be from 0 to 6"), ("((a + b) | a) == b", "from 0 to 7")):
            with self.assertRaisesRegex(RuleError, error):
                check(parse(text, ports), ports, 2)
        for text in ("(a >> 1) == b", "words[count - 1]", "(count - a) >> 1", "(a & 1) == 0", "((a + b) | a) == 5"):
            check(parse(text, ports), ports, 2)


@needs_antt
@needs_verilator
class Copies(unittest.TestCase):
    """AnTT's copy of a circuit has to do what the circuit does. If not, the agent refuses a proof."""

    def differs(self, source: str, contract: dict) -> str:
        name = read_ports(source)[0]
        contract, circuit = ClockedContract(source, {"clock": "clk", "reset": "rst"} | contract), Circuit(source, name, "clk")
        with tempfile.TemporaryDirectory() as build, mock.patch.object(antt, "BUILD", Path(build)), \
                Tester(contract, source, circuit.inside()) as tester:
            return invariant.Induction(contract, circuit).compare(tester.example)

    def test_a_negative_register_can_be_compared(self):
        """The simulation showed it with a sign, so the agent took the translation of a correct circuit for wrong."""
        self.assertEqual("", self.differs("""module down (input logic clk, input logic rst, input logic go, output logic [3:0] y);
            logic signed [3:0] n; assign y = n; always_ff @(posedge clk) if (rst) n <= 0; else if (go) n <= n - 1; endmodule""",
            {"counts": {"steps": "go"}, "rules": [{"then": {"y": "0 - steps"}}]}))

    def test_a_shifted_number_stays_together(self):
        """AnTT read bit_xor n (d % 4) * 4 as (bit_xor n (d % 4)) * 4."""
        self.assertEqual("", self.differs("""module mix (input logic clk, input logic rst, input logic [3:0] d, output logic [3:0] y);
            logic [3:0] n; assign y = n; always_ff @(posedge clk) if (rst) n <= 1; else n <= n ^ {d[1:0], 2'b00}; endmodule""",
            {"rules": [{"when": "d == 0", "then": {"y": "1"}}]}))


if __name__ == "__main__":
    unittest.main()
