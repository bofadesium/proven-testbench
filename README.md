# Proven testbench

An agent that tests a SystemVerilog circuit against a contract that you approve, and backs its answers with a proof or a
simulation.

**Circuits without memory**, such as a decoder or an ALU. The contract is the function table in the datasheet.

1. NVIDIA Nemotron 3.5 Super VL, on [Nebius Token Factory](https://tokenfactory.nebius.com), copies the table from a
   picture, and you approve the copy.
2. Nemotron writes a model of the circuit. The proof checker of [Rattle](https://github.com/anthropics/rattle) accepts it
   only with a proof that it follows the approved table.
3. Verilator compares the circuit with the proven answer key on every input.

**Circuits with memory**, such as a queue. You write a short contract.

1. Verilator runs the circuit on random sequences of inputs.
2. If they all pass, Nemotron has to give either facts from which the proof checker proves the circuit right for every
   sequence, or a sequence that breaks it, which the simulation has to confirm.

A proof covers only what the contract says, so a person still has to check the contract.

**[Set up and run the agent](testbench-agent/README.md)**. That page also has the measured results and the limits.

## What is here

| Folder | What it has |
|---|---|
| [`testbench-agent/`](testbench-agent/) | The agent, example circuits with contracts and bugs, and two DE2-115 board projects that have not been compiled in Quartus yet |
| [`march-test/`](march-test/) | Tests for a RAM that Nemotron designs, with a proof of which faults they catch at any size, and a DE2-115 board project that has not been compiled in Quartus yet |
| `nemotron-starter/` | A small web app that asks Nemotron about an image or PDF page, with one example tool |

## Get a key

Join the [Nebius Builder Program](https://dev.nebius.com/builders), then create an API key at
[tokenfactory.nebius.com](https://tokenfactory.nebius.com). Never commit it. Git ignores `.env`.

## Run the starter app

You need Python 3.10 or newer.

Windows (PowerShell):

```powershell
cd nemotron-starter
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
.venv\Scripts\python app.py
```

Linux, WSL2 or macOS:

```sh
cd nemotron-starter
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
nano .env
.venv/bin/python app.py
```

Paste the key after `NEBIUS_API_KEY=` in `.env`. Then open <http://127.0.0.1:5000>, click
**Use the sample receipt** and click **Ask**. The receipt is made up, and its total is wrong on purpose:
the items add up to 31.25, and it says 33.25. A question about it cost about $0.0007 on 2026-12-26.

## Tests

None of them needs a key. Set up each folder first. Without the proof checker, some of the agent's tests are skipped.

```sh
(cd testbench-agent && .venv/bin/python -m unittest)
(cd march-test && python3 -m unittest)     # needs the proof checker and Verilator
(cd nemotron-starter && .venv/bin/python -m unittest discover tests)
```

## License

Apache 2.0. See [LICENSE](LICENSE).
