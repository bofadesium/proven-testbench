"""The baseline to beat: an ordinary answer key, which Nemotron writes in Python straight from the same picture."""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from read_table import header_of
from rules import Port, read_ports
from token_factory import Nemotron, picture

PROMPT = """The picture shows the function table of a digital circuit, which this SystemVerilog module implements:

{header}

I want to test the module against a reference model. Write that model in Python, from the picture: a function
expected({inputs}) that takes the module's inputs as unsigned integers and returns {outputs}.
Take everything from the picture, also the notes around the table that say how to read it.
A port that ends in _n is the same signal as the name with a bar, with the same level: L is 0 and H is 1.
Reply with one ```python block that holds the whole function."""

RUN = """
import itertools, json, sys
job = json.loads(sys.argv[1])
key = []
for values in itertools.product(*(range(2 ** bits) for bits in job["inputs"])):
    outputs = expected(*values)
    outputs = outputs if isinstance(outputs, (tuple, list)) else (outputs,)
    if len(outputs) != len(job["outputs"]):
        raise ValueError(f"{len(outputs)} outputs instead of {len(job['outputs'])}")
    word = 0
    for value, bits in zip(outputs, job["outputs"]):
        word = word << bits | int(value) % 2 ** bits
    key.append(word)
print(json.dumps(key))
"""


class NoKey(Exception):
    """The model's program can't be used."""


def write_key(model: Nemotron, circuit: Path, image: Path, effort: str = "medium") -> tuple[list[int], str]:
    """Asks for the program, and runs it for every input. Returns the answer key and the program."""
    source = circuit.read_text()
    _, inputs, outputs = read_ports(source)
    names = [port.name for port in outputs]
    prompt = PROMPT.format(header=header_of(source), inputs=", ".join(port.name for port in inputs),
                           outputs=names[0] if len(names) == 1 else f"the tuple ({', '.join(names)})")
    reply = model.ask([{"role": "user", "content": [picture(image), {"type": "text", "text": prompt}]}], effort)
    blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", reply.text, re.S)
    if not blocks:
        raise NoKey("there is no program in the answer")
    return run_key(blocks[-1], inputs, outputs), blocks[-1]


def run_key(program: str, inputs: list[Port], outputs: list[Port]) -> list[int]:
    """Runs the program on its own, without the environment, where the API key is."""
    job = json.dumps({"inputs": [port.bits for port in inputs], "outputs": [port.bits for port in outputs]})
    with tempfile.TemporaryDirectory() as folder:
        try:
            run = subprocess.run([sys.executable, "-I", "-c", program + RUN, job], cwd=folder, env={},
                                 capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as error:
            raise NoKey("the program takes too long") from error
    if run.returncode:
        raise NoKey(run.stderr.strip().splitlines()[-1])
    return json.loads(run.stdout.splitlines()[-1])
