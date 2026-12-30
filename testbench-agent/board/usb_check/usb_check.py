"""Tries every switch setting of a DE2-115 project on the real board, over the USB cable, and compares it with a simulation.

Quartus builds the project with a small block that lets the computer set the switches and read the lights and digits. The same
source runs in Verilator. Both have to show the same for every setting.

    python3 usb_check.py alu                      # or decoder, or ram
    python3 usb_check.py alu --quartus ~/intelFPGA_lite/22.1std/quartus/bin
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENT = HERE.parents[1]
sys.path.insert(0, str(AGENT))

from simulate import verilator  # noqa: E402

PASS = 4 * 2 ** 15  # clocks in which key_check goes through all inputs of the ALU twice
TEST = 65_536  # clocks for each step of a RAM test
BOARDS = {  # the project, the switches it uses, and how long the lights take: after SW17, and after any other switch
    "decoder": (HERE.parent / "de2_115/dec138_board.qsf", 0x2003F, 1000, 16),
    "alu": (AGENT / "designs/lab9ALU/board/lab9ALU_board.qsf", 0x27FFF, 2 * PASS, 16),
    "ram": (AGENT.parent / "march-test/board/march_board.qsf", 0x201FF, None, None),
}


def settings(name: str) -> list[tuple[int, int]]:
    """Every setting of the switches that the project uses, and the clocks to wait before reading the lights."""
    _, used, slow, fast = BOARDS[name]
    values = [value for value in range(2 ** 18) if value & ~used == 0]
    if name == "ram":  # the switches count from the next test on, so two tests have to pass
        steps = [int(word, 16) for word in (BOARDS[name][0].parent / "steps.hex").read_text().split()]
        length = [next(i for i, word in enumerate(steps[start:]) if word & 16) + 2 for start in (0, 32)]
        longest = max(length) * TEST
        return [(value, longest + length[value >> 17] * TEST) for value in values]
    return [(value, slow if value & 0x1FFFF == 0 else fast) for value in values]


def prepare(name: str, folder: Path) -> str:
    """Puts everything that the project needs into one folder, together with the block for the USB cable."""
    def put(file: str, text: str) -> None:  # a file that stays the same keeps its date, so Quartus needn't run again
        if not (folder / file).exists() or (folder / file).read_text() != text:
            (folder / file).write_text(text)

    project = BOARDS[name][0]
    text, top = project.read_text(), project.stem
    folder.mkdir(parents=True, exist_ok=True)
    for file in [*(project.parent / found for found in re.findall(r"-name SYSTEMVERILOG_FILE (\S+)", text)),
                 *project.parent.glob("*.key"), *project.parent.glob("*.hex"),
                 HERE / "usb_check.sv", HERE / "usb_check_tb.sv"]:
        put(file.name, file.read_text())
    macros = [f"BOARD={top}"] + ["NO_DIGITS=1"] * ("HEX0" not in project.with_suffix(".sv").read_text())
    text = re.sub(r"(-name SYSTEMVERILOG_FILE )(?:\S*/)?(\S+)", r"\1\2", text)
    text = text.replace(f"-name TOP_LEVEL_ENTITY {top}", "-name TOP_LEVEL_ENTITY usb_check")
    text = re.sub(r"-name SDC_FILE \S+", "-name SDC_FILE usb_check.sdc", text)
    text += "\nset_global_assignment -name SYSTEMVERILOG_FILE usb_check.sv\n"
    text += "".join(f'set_global_assignment -name VERILOG_MACRO "{macro}"\n' for macro in macros)
    put("project.txt", text)
    if (folder / "project.txt").stat().st_mtime > mtime(folder / "usb_check.qsf"):  # Quartus adds lines to this one
        put("usb_check.qsf", text)
    put("usb_check.qpf", 'PROJECT_REVISION = "usb_check"\n')
    put("usb_check.sdc", project.with_suffix(".sdc").read_text())
    put("settings.txt", "".join(
        f"{value:05x} {0 if clocks < 5000 else clocks // 50_000 + 2} {clocks}\n" for value, clocks in settings(name)))
    return " ".join(f"+define+{macro}" for macro in macros)


def mtime(file: Path) -> float:
    return file.stat().st_mtime if file.exists() else 0.0


def run(command: list, folder: Path, **more) -> str:
    done = subprocess.run([str(part) for part in command], cwd=folder, capture_output=True, text=True, **more)
    if done.returncode:
        raise SystemExit(f"{command[0]} failed:\n{(done.stdout + done.stderr)[-3000:]}")
    return done.stdout


def simulated(folder: Path, defines: str) -> Path:
    command, environment = verilator()
    sources = sorted(file.name for file in folder.glob("*.sv"))
    run([command, "--binary", "-Wno-fatal", "-Wno-lint", "-O3", "-CFLAGS", "-std=c++20", "--Mdir", "simulation", "--top-module",
         "usb_check_tb", *defines.split(), *sources], folder, env=environment)

    lines = (folder / "settings.txt").read_text().splitlines()
    parts = min(os.cpu_count() or 1, len(lines))
    longest = max(int(line.split()[2]) for line in lines)

    def part(number: int) -> str:
        first, *rest = lines[number * len(lines) // parts:(number + 1) * len(lines) // parts]
        first = f"{first.rsplit(' ', 1)[0]} {longest}"  # each part starts with the board as after loading
        (folder / f"simulation/settings{number}.txt").write_text("\n".join([first, *rest]) + "\n")
        run(["simulation/Vusb_check_tb", f"+settings=simulation/settings{number}.txt", f"+results=simulation/results{number}.txt"],
            folder)
        return (folder / f"simulation/results{number}.txt").read_text()

    with ThreadPoolExecutor(parts) as pool:
        (folder / "simulated.txt").write_text("".join(pool.map(part, range(parts))))
    return folder / "simulated.txt"


def build(folder: Path, quartus: Path) -> None:
    newest = max(mtime(file) for kind in ("*.sv", "*.key", "*.hex", "*.sdc", "project.txt") for file in folder.glob(kind))
    if mtime(folder / "output_files/usb_check.sof") < newest:
        run([quartus / "quartus_sh", "--flow", "compile", "usb_check"], folder)
    if "(169085)" in (folder / "output_files/usb_check.fit.rpt").read_text(errors="replace"):
        raise SystemExit("Quartus put ports on pins of its own choice, which may belong to other chips. Don't load this.")


def measured(folder: Path, quartus: Path) -> Path:
    run([quartus / "quartus_pgm", "-m", "jtag", "-o", "p;output_files/usb_check.sof"], folder)
    said = run([quartus / "quartus_stp", "-t", HERE / "usb_check.tcl", "settings.txt", "measured.txt"], folder)
    print("\n".join(line for line in said.splitlines() if line.startswith(("Board:", "Switches", "Read "))))
    return folder / "measured.txt"


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    arguments.add_argument("board", choices=BOARDS)
    arguments.add_argument("--quartus", type=Path, help="the folder with quartus_sh, if it isn't on the PATH")
    arguments.add_argument("--folder", type=Path, help="where to build and keep the results (default: build/<board>)")
    arguments.add_argument("--only", choices=("build", "board", "simulation"), help="do one part. The results are printed as a "
                           "hash, so that a board and a simulation on two computers can be compared")
    given = arguments.parse_args()
    folder = (given.folder or HERE / "build" / given.board).resolve()
    found = shutil.which("quartus_sh", path=given.quartus and str(given.quartus))
    if not found and given.only != "simulation":
        arguments.error("quartus_sh isn't there. Give its folder with --quartus")
    quartus = Path(found or "").parent
    defines = prepare(given.board, folder)
    results = []
    if given.only != "simulation":
        build(folder, quartus)
    if given.only not in ("simulation", "build"):
        results.append(measured(folder, quartus))
    if given.only not in ("board", "build"):
        results.append(simulated(folder, defines))
    texts = [file.read_text() for file in results]
    for file, text in zip(results, texts):
        print(f"{file.name}: {len(text.splitlines()):,} settings, SHA-256 {hashlib.sha256(text.encode()).hexdigest()}")
    if len(texts) == 2:
        wrong = [pair for pair in zip(*(text.splitlines() for text in texts), strict=True) if pair[0] != pair[1]]
        print(f"The board and the simulation differ for {len(wrong):,} settings")
        for on_board, in_simulation in wrong[:5]:
            print(f"  board {on_board}\n  sim.  {in_simulation}")
        sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
