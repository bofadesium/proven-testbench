"""Checks the replay of recorded answers: python3 -m unittest"""
import contextlib
import io
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import replay
from test_agent import needs_antt, needs_verilator


def shown(name: str) -> str:
    """What a demonstration prints, with no way to reach a network."""
    with contextlib.redirect_stdout(io.StringIO()) as out, \
            mock.patch.object(socket.socket, "connect", side_effect=AssertionError("a replay may not use the network")):
        replay.DEMOS[name]()
    return out.getvalue()


class Replay(unittest.TestCase):
    def test_gives_only_what_was_recorded(self):
        model = replay.Recorded(["one"])
        self.assertEqual(model.ask([]).text, "one")
        self.assertRaisesRegex(RuntimeError, "more answers than were recorded", model.ask, [])

    def test_marks_every_recorded_line(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            replay.recorded("one\n\ntwo")
        self.assertEqual(out.getvalue(), "recorded: one\nrecorded:\nrecorded: two\n")

    @needs_verilator
    def test_says_when_nothing_was_proven(self):
        with mock.patch.dict("os.environ", ANTT_HOME="/nowhere"):
            text = shown("alu")
        self.assertIn("Nemotron's model is NOT checked here", text)
        self.assertIn("lab9ALU.sv: 8,192 of 32,768 cases fail", text)

    @needs_antt
    @needs_verilator
    def test_checks_the_models_again(self):
        text = shown("alu")
        self.assertLess(text.index("AnTT, now: refused"), text.index("AnTT, now: proved"))
        self.assertIn("fixed.sv: all 32,768 cases pass", text)
        self.assertIn("dec138.sv: 4 of 64 cases fail", shown("decoder"))

    @needs_antt
    @needs_verilator
    def test_a_wrong_recorded_model_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copytree(replay.RECORDED, folder, dirs_exist_ok=True)
            attempts = Path(folder) / "decoder/attempts.json"
            attempts.write_text(attempts.read_text().replace("then 251", "then 253"))
            with mock.patch.object(replay, "RECORDED", Path(folder)), \
                    self.assertRaisesRegex(SystemExit, "no proven answer key"):
                shown("decoder")

    @needs_verilator
    def test_the_simulation_confirms_the_inputs_for_the_queue(self):
        text = shown("queue")
        for part in ("all 2,000 random sequences of 100 steps pass", "fifo8_buggy.sv fails", "At edge 257, empty has to be 0",
                     "fifo8.sv, passes"):
            self.assertIn(part, text)

    @needs_antt
    def test_judges_the_ram_tests_again(self):
        text = shown("ram")
        self.assertIn("The shortest proven test is the one in answer 7. It goes to each address 22 times", text)
        self.assertNotIn("NOT what it said", text)


if __name__ == "__main__":
    unittest.main()
