"""Another baseline: an ordinary testbench, which Nemotron writes in SystemVerilog from the same picture or contract."""
import re
import subprocess
import tempfile
from pathlib import Path

from read_table import header_of
from rules import read_ports
from simulate import build, connections
from token_factory import Nemotron, picture

PROMPT = """{given}

```systemverilog
{header}
```

Write a self-checking SystemVerilog testbench that finds out whether an implementation of this module is right. Test it as thoroughly
as you think is needed to find any bug. Take the expected values from the {source}.
{naming}The module is in another file, so don't write it again. The testbench is a module named testbench, without ports. It has to run in
Verilator 5 with --timing, without a wave file. It prints TEST PASSED at the end if every check passed, or otherwise TEST FAILED,
and then calls $finish.
Reply with one ```systemverilog block that holds the whole testbench."""
SECONDS = 60  # for one run
FIXES = 2  # how often an answer that doesn't build goes back


class NoTestbench(Exception):
    """The answers can't be used."""


def write_testbench(model: Nemotron, source: str, image: Path | None, contract: str = "") -> tuple[str, int]:
    """Asks for a testbench until it builds. Only errors of the compiler go back, never how the circuit did."""
    text = PROMPT.format(
        given="The picture shows the function table of a digital circuit, which this SystemVerilog module implements:" if image else
        f"{contract}\nThis SystemVerilog module implements that contract:",
        header=header_of(source), source="picture, also from the notes around the table that say how to read it" if image else "contract",
        naming="A port that ends in _n is the same signal as the name with a bar, with the same level: L is 0 and H is 1.\n" if image else "")
    messages = [{"role": "user", "content": [picture(image), {"type": "text", "text": text}] if image else text}]
    for number in range(1 + FIXES):
        reply = model.ask(messages)
        blocks = re.findall(r"```(?:systemverilog|verilog|sv)?\s*\n(.*?)```", reply.text, re.S)
        problem = "There is no ```systemverilog block in the answer." if not blocks else trouble(source, blocks[-1])
        if not problem:
            return blocks[-1], number
        messages += [{"role": "assistant", "content": reply.text},
                     {"role": "user", "content": f"{problem[:3000]}\n\nSend the whole testbench again, corrected."}]
    raise NoTestbench(problem)


def trouble(source: str, bench: str) -> str:
    with tempfile.TemporaryDirectory() as folder:
        try:
            build(Path(folder), source, bench)
        except RuntimeError as error:
            return str(error)
    return ""


def switchable(versions: list[str]) -> str:
    """One circuit that acts as any of its versions, chosen by +version=N, so that a testbench is built only once.

    It also counts the different inputs that it gets.
    """
    name, inputs, outputs = read_ports(versions[0])
    texts = []
    for number, text in enumerate(versions):
        for module in set(re.findall(r"^\s*module\s+(\w+)", text, re.M)):
            text = re.sub(rf"(?<![\w.]){module}\b", f"{module}_v{number}", text)
        texts.append(text)
    n, m = sum(port.bits for port in inputs), sum(port.bits for port in outputs)
    copies = "\n".join(f"    {name}_v{number} copy_{number} ({', '.join(connections(inputs, 'in') + connections(outputs, f'out[{number}]'))});"
                       for number in range(len(versions)))
    return "\n".join(texts) + f"""
{header_of(versions[0])}
    int version;
    wire [{n - 1}:0] in = {{{', '.join(port.name for port in inputs)}}};
    wire [{m - 1}:0] out [0:{len(versions) - 1}];
    bit tried [bit [{n - 1}:0]];
    initial if (!$value$plusargs("version=%d", version)) version = 0;
{copies}
    assign {{{', '.join(port.name for port in outputs)}}} = out[version];
    initial #0 if (!$isunknown(in)) tried[in] = 1;
    always @(in) if (!$isunknown(in)) tried[in] = 1;
    final $display("TRIED %0d", tried.num());
endmodule
"""


def run_testbench(bench: str, versions: list[str], clocked: bool = False) -> tuple[list[str], int]:
    """What the testbench says about each version: passed, failed, or nothing. Also how many inputs it tried on the first.

    If the first version doesn't pass, it doesn't go on. With a clock, each version is built by itself and the inputs aren't
    counted: another module around the circuit could change what a testbench sees that sets its inputs at the clock edge.
    """
    verdicts, tried = [], 0
    with tempfile.TemporaryDirectory() as home:
        for number, version in enumerate(versions):
            folder = Path(home) / (str(number) if clocked else "all")
            if clocked or not number:
                folder.mkdir()
                command = build(folder, version if clocked else switchable(versions), bench)
            try:
                printed = subprocess.run([*command, f"+version={number}"], cwd=folder, capture_output=True, text=True,
                                         timeout=SECONDS).stdout
            except subprocess.TimeoutExpired:
                printed = ""
            verdicts.append("failed" if "TEST FAILED" in printed else "passed" if "TEST PASSED" in printed else "nothing")
            if not number and (count := re.search(r"^TRIED (\d+)", printed, re.M)):
                tried = int(count[1])
            if verdicts[0] != "passed":
                break  # such a testbench is of no use, whatever it says about the others
    return verdicts, tried
