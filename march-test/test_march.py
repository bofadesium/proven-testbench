"""python3 -m unittest: needs AnTT and Verilator, and calls no model."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import simulate
from march import FAULTS, KNOWN, STARTS, parse
from prover import accept, judge, theorems, trace


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.test = parse(KNOWN["MATS+"])
        cls.verdict = judge(cls.test)

    def test_notation(self):
        self.assertEqual(str(parse("up( w0 ); down(r0, w1)")), "up(w0) down(r0,w1)")
        self.assertEqual(parse("up(w0) down(r0,w1)").words(), [0b01010, 0b00100, 0b11111])
        for text in ("", "up()", "up(w2)", "sideways(w0)", "up(w0) and more"):
            self.assertRaises(ValueError, parse, text)

    def test_literature(self):
        # MATS+ overlooks a cell that can't change to 0, and March SS catches everything
        self.assertTrue(self.verdict.fair)
        self.assertIn("no_change_to-0", self.verdict.missed())
        self.assertNotIn("no_change_to-1", self.verdict.missed())
        self.assertEqual(judge(parse(KNOWN["March SS"])).missed(), [])
        self.assertEqual({name.split("-")[0] for name in judge(parse(KNOWN["March C-"])).missed()},
                         {"read_flips_later", "rewrite_flips", "rewrite_sets"})

    def test_unfair(self):
        self.assertFalse(judge(parse("up(r0)")).fair)

    def test_says_what_is_wrong_with_a_test(self):
        for text, reason in (("hello", "not a march test"), ("up(" + "w0," * 32 + "w0)", "more than 32 steps"),
                             ("up(r0,w1)", "A memory without a fault fails this test")):
            done = subprocess.run([sys.executable, simulate.RTL.parent / "check.py", text], capture_output=True, text=True)
            self.assertIn(reason, done.stderr)
            self.assertNotIn("Traceback", done.stderr)

    def test_a_false_claim_is_refused(self):
        everything = self.verdict.noticed | {"no_change_to-0": [True] * 8}
        with self.assertRaisesRegex(RuntimeError, "catches-no_change_to-0"):
            accept(theorems(self.test, True, everything))
        nothing = self.verdict.noticed | {"stuck_at-0": [False] * 8}
        with self.assertRaisesRegex(RuntimeError, "overlooks-stuck_at-0"):
            accept(theorems(self.test, True, nothing))

    def test_trace(self):
        fault = next(fault for fault in FAULTS if fault.name == "no_change_to-0")
        steps = trace(self.test, fault, STARTS[0])
        self.assertEqual(len(steps), 2 * self.test.steps)
        self.assertFalse(any(wrong for *_, wrong in steps))

    def test_simulation(self):
        with tempfile.TemporaryDirectory() as folder:
            program = simulate.build(4, Path(folder))
            runs, wrong, _ = simulate.run(program, self.test, self.verdict)
            self.assertEqual((runs, wrong), (60 * 4 * 16 * 15, 0))
            # with the answers of another test, the simulation has to disagree
            self.assertGreater(simulate.run(program, parse(KNOWN["March C-"]), self.verdict)[1], 0)

    def test_board(self):
        board = simulate.RTL.parent / "board"
        with tempfile.TemporaryDirectory() as folder:
            program = simulate.verilate(Path(folder), "march_board_tb", board / "march_board_tb.sv", board / "march_board.sv",
                                        simulate.RTL / "march_engine.sv", simulate.RTL / "faulty_ram.sv")
            said = subprocess.run([program, "+count=8"], cwd=board, capture_output=True, text=True).stdout
        self.assertRegex(said, r"SETTINGS 8 CAUGHT [1-7] BAD 0")


if __name__ == "__main__":
    unittest.main()
