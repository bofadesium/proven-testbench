"""Circuits and contracts that try to get a pass that they don't deserve, or that a stricter check could wrongly refuse."""
import contextlib
import io
import multiprocessing
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import agent
import antt
import invariant
from agent import load_contract
from bugs import versions_of
from clocked import ClockedContract
from netlist import Circuit, as_built
from rules import Contract, Port, RuleError, read_ports
from sequences import Tester
from simulate import simulate
from test_agent import needs_antt, needs_verilator, queue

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
        source = "module gate (input wire a, input wire b, output wire y); assign y = b; assign y = a; endmodule"
        self.assertTrue(as_built(source, "gate").conflict)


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


@needs_verilator
class Queues(unittest.TestCase):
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
@needs_verilator
class SignedRegisters(unittest.TestCase):
    def test_a_negative_register_can_be_compared(self):
        """The simulation showed it with a sign, so the agent took the translation of a correct circuit for wrong."""
        source = """module down (input logic clk, input logic rst, input logic go, output logic [3:0] y); logic signed [3:0] n;
            assign y = n; always_ff @(posedge clk) if (rst) n <= 0; else if (go) n <= n - 1; endmodule"""
        contract = ClockedContract(source, {"clock": "clk", "reset": "rst", "counts": {"steps": "go"}, "rules": [{"then": {"y": "0 - steps"}}]})
        circuit = Circuit(source, "down", "clk")
        with tempfile.TemporaryDirectory() as build, mock.patch.object(antt, "BUILD", Path(build)), \
                Tester(contract, source, circuit.inside()) as tester:
            self.assertEqual(invariant.Induction(contract, circuit).compare(tester.example), "")


if __name__ == "__main__":
    unittest.main()
