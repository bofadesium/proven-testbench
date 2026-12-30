"""Checks the DE2-115 projects: the lights and displays for every switch setting, and the pins. None of this needs a board."""
import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from simulate import verilator
from test_agent import needs_verilator

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "board/usb_check"))

import usb_check  # noqa: E402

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


def ports(source: str) -> set[str]:
    """Every bit of the ports of the first module in a source."""
    header = source.split(");")[0]
    return {f"{name}[{bit}]" for name, width in WIDTHS.items() if re.search(rf"\b{name}\b", header)
            for bit in range(width)} | {"CLOCK_50"}


def pins(project: str) -> dict[str, str]:
    return {port: pin for pin, port in re.findall(r"^set_location_assignment (PIN_\w+) -to (\S+)$", project, re.M)}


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
            wanted = ports(project.with_suffix(".sv").read_text())
            self.assertEqual(set(pins(text)), wanted)
            self.assertEqual(max(Counter(pins(text).values()).values()), 1)
            self.assertEqual(set(re.findall(r"IO_STANDARD \"[^\"]+\" -to (\S+)", text)), wanted)
            for port, pin in pins(text).items():  # the three projects agree
                self.assertEqual(everywhere.setdefault(port, pin), pin)

    @needs_verilator
    def test_check_over_usb(self):
        """Every port of the check has a pin, or Quartus would pick one, which may belong to another chip on the board. And the
        simulation still gives what the real board gave."""
        command, environment = verilator()
        readme = (HERE / "board/usb_check/README.md").read_text()
        real = {name: digest for digest, name in re.findall(r"^([0-9a-f]{64})  (\w+)$", readme, re.M)}
        self.assertEqual(set(real), set(usb_check.BOARDS))
        for name in real:
            with tempfile.TemporaryDirectory() as folder:
                defines = usb_check.prepare(name, Path(folder))
                source = subprocess.run([command, "-E", "-P", *defines.split(), "usb_check.sv"], cwd=folder, env=environment,
                                        capture_output=True, text=True, check=True).stdout
                self.assertEqual(set(pins((Path(folder) / "usb_check.qsf").read_text())), ports(source))
                if name != "ram":  # that one takes minutes
                    shown = usb_check.simulated(Path(folder), defines).read_text()
                    self.assertEqual(hashlib.sha256(shown.encode()).hexdigest(), real[name])


if __name__ == "__main__":
    unittest.main()
