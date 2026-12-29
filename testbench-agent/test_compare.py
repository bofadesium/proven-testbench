"""Checks how ordinary testbenches are measured, without calling a model."""
import unittest

from compare_tests import after_corrections
from mutants import candidates, mutants
from plain_testbench import run_testbench
from read_table import Reading
from rules import read_ports
from table import Doubt, Table
from test_agent import GATE, MODULE, TABLE, changed, needs_verilator


class OrdinaryTests(unittest.TestCase):
    """The measurement of ordinary testbenches."""

    def test_a_mutant_has_one_change_behind_the_header(self):
        texts = [text for _, text in candidates(MODULE)]
        self.assertEqual(len(texts), 6)  # the four bits of 4'b1111, the ! and 1'b0
        self.assertTrue(all(read_ports(text) == GATE and text != MODULE for text in texts))

    @needs_verilator
    def test_a_mutant_that_changes_nothing_is_left_out(self):
        same = MODULE.replace("y = 4'b1111;", "y = 4'b1110;").replace("if (!en_n)", "y = 4'b1111;\n        if (!en_n)")
        self.assertEqual(len(mutants(same)), 6)  # four of its ten candidates change what is overwritten at once

    @needs_verilator
    def test_a_testbench_judges_every_version(self):
        def bench(cases: str) -> str:
            return f"""module testbench;
                logic en_n; logic [1:0] sel; logic [3:0] y; int wrong = 0;
                gate dut (.*);
                initial begin
                    for (int i = 0; i < {cases}; i++) begin
                        {{en_n, sel}} = 3'(i); #1;
                        if (y !== (en_n ? 4'hF : ~(4'd1 << sel))) wrong++;
                    end
                    if (wrong > 0) $display("TEST FAILED"); else $display("TEST PASSED");
                    $finish;
                end
            endmodule"""

        versions = [MODULE, MODULE.replace("y[sel]", "y[~sel]"), MODULE.replace("if (!en_n) ", "")]
        self.assertEqual(run_testbench(bench("8"), versions), (["passed", "failed", "failed"], 8))
        self.assertEqual(run_testbench(bench("4"), versions), (["passed", "failed", "passed"], 4))  # it never disables the circuit
        self.assertEqual(run_testbench(bench("8"), versions, clocked=True)[0], ["passed", "failed", "failed"])
        self.assertEqual(run_testbench("module testbench; initial $finish; endmodule", versions[:1])[0], ["nothing"])

    def test_a_person_corrects_only_what_is_marked(self):
        right = Table.from_json(*GATE, TABLE)
        wrong = Table.from_json(*GATE, changed(1, 3, "H"))
        doubt = Doubt(1, 3, (("H", "1", 3), ("L", "0", 2)))
        for doubts, unread, result in (([doubt], {}, True), ([], {1: ""}, True), ([], {2: ""}, False)):
            self.assertEqual(after_corrections(Reading(wrong, doubts, 5, unread), right), result)


if __name__ == "__main__":
    unittest.main()
