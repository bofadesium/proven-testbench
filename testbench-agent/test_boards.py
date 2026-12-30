"""Checks the DE2-115 projects: the lights and displays for every switch setting, and the pins. Neither needs a board."""
import re
import subprocess
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from simulate import verilator
from test_agent import needs_verilator

HERE = Path(__file__).resolve().parent
PROJECTS = [HERE / "board/de2_115/dec138_board.qsf", HERE / "designs/lab9ALU/board/lab9ALU_board.qsf",
            HERE.parent / "march-test/board/march_board.qsf"]
WIDTHS = {"SW": 18, "LEDR": 18, "LEDG": 9, **{f"HEX{n}": 7 for n in range(8)}}


def simulated(project: Path) -> str:
    """Runs the testbench beside a project on the files that the project gives to Quartus."""
    sources = [project.parent / name for name in re.findall(r"-name SYSTEMVERILOG_FILE (\S+)", project.read_text())]
    command, environment = verilator()
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run([command, "--binary", "-Wno-fatal", "-O3", "-CFLAGS", "-std=c++20", "--Mdir", folder,
                               "--top-module", f"{project.stem}_tb", project.parent / f"{project.stem}_tb.sv", *sources],
                              env=environment, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(done.stderr[-2000:])
        return subprocess.run([f"{folder}/V{project.stem}_tb"], cwd=project.parent, capture_output=True, text=True).stdout


class Boards(unittest.TestCase):
    @needs_verilator
    def test_decoder(self):
        self.assertIn("SETTINGS 128 DIFFER 4 BAD 0", simulated(PROJECTS[0]))

    @needs_verilator
    def test_alu(self):
        self.assertIn("SETTINGS 65536 DIFFER 8192 BAD 0", simulated(PROJECTS[1]))

    def test_pins(self):
        everywhere = {}
        for project in PROJECTS:
            text = project.read_text()
            top = project.with_suffix(".sv").read_text()
            pins = {port: pin for pin, port in re.findall(r"^set_location_assignment (PIN_\w+) -to (\S+)$", text, re.M)}
            ports = {f"{name}[{bit}]" for name, width in WIDTHS.items() if re.search(rf"\b{name}\b", top.split(");")[0])
                     for bit in range(width)} | {"CLOCK_50"}
            self.assertEqual(set(pins), ports)
            self.assertEqual(max(Counter(pins.values()).values()), 1)
            self.assertEqual(set(re.findall(r"IO_STANDARD \"[^\"]+\" -to (\S+)", text)), ports)
            for port, pin in pins.items():  # the three projects agree
                self.assertEqual(everywhere.setdefault(port, pin), pin)


if __name__ == "__main__":
    unittest.main()
