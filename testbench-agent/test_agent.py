"""Checks the agent's own logic, without calling a model: python3 -m unittest"""
import json
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import antt
import read_table
import write_model
from agent import load_contract
from bugs import Bug, versions_of
from compare import score
from rules import Contract, Port, RuleError, evaluate, parse, read_ports
from simulate import responses, simulate, verilator
from table import Table, merge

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
OPERANDS = ["a", "b", "c", "a[2]", "b[3:1]", "4'd9", "2'b10", "7", "1'b1", "3'sd5", "{a, c}", "{b[0], a[3:2]}",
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


class Scripted:
    """Stands in for Nemotron, and records what it was sent."""

    def __init__(self, *answers: str):
        self.answers, self.sent, self.spent = list(answers), [], 0.0

    def ask(self, messages, effort="medium"):
        self.sent.append(list(messages))
        return SimpleNamespace(text=self.answers.pop(0), cost=0.5, finished=True)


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


class Tables(unittest.TestCase):
    def test_becomes_rules(self):
        contract = Table.from_json(*GATE, TABLE).contract()
        self.assertIsNone(contract.problem())
        self.assertEqual(contract.expected(), KEY)
        self.assertEqual(contract.rules[1].text, "when en_n == 0 && sel == 2'b00: y = 4'b1110")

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
        self.assertIn("- H is `1` in row 1, 2, 3, 4, 5, and `0` in row 5", table.markdown())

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
        folder = antt.write_project(self.ADDER, antt.imports(text) + "\n" + text)
        (folder / "src/Check.antt").unlink()
        (folder / "src/Lib.antt").write_text("pub mod Words\npub mod Contract\npub mod Model\n")
        checked = antt.run(folder, "check", "src")
        self.assertIn("src/Model.antt: 220 declaration(s) admitted, 0 rejected, 0 with holes",
                      checked.stdout + checked.stderr)

    def test_knows_the_width_of_bit_operations(self):
        contract = Contract("logic", [Port("a", 6), Port("b", 6)], [Port("y", 6)],
                            [{"when": "a > b", "then": {"y": "a ^ b"}}, {"when": "a <= b", "then": {"y": "a | b"}}])
        model = "model : ℕ → ℕ → ℕ\nmodel a b = if ltb b a then bit_xor a b else bit_or a b"
        self.assertTrue(write_model.check(contract, model).proven)


class Bugs(unittest.TestCase):
    def test_each_edit_fits_one_place(self):
        for folder in DESIGNS.iterdir():
            if (folder / "bugs.json").exists():
                good, buggy = versions_of(folder)
                self.assertEqual(len(buggy), 7)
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

    def test_an_undriven_output_fails(self):
        self.assertEqual(simulate(*GATE, MODULE.replace("y = 4'b1111;", "y = 4'bz111;"), KEY).failures > 0, True)


if __name__ == "__main__":
    unittest.main()
